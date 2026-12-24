"""In-process Python bindings for the Vector DB C SDK."""

from __future__ import annotations

from array import array
from collections.abc import Iterable
import ctypes as C
from dataclasses import dataclass
from importlib import import_module
import operator
import os
from pathlib import Path
from struct import Struct
import sys
import sysconfig
from threading import Lock, RLock
from weakref import finalize

__all__ = [
    "CompactionStats", "DatabaseInfo", "DocumentCollection", "DocumentHit", "ReadSession",
    "SearchHit", "VectorDB", "VectorDBError",
]

_LIBRARY_NAME = {"darwin": "libvector_db.dylib", "win32": "vector_db.dll"}.get(sys.platform, "libvector_db.so")
_DEFAULT_LIBRARY = (Path(__file__).resolve().parent / "../../../build" / _LIBRARY_NAME).resolve()


class VectorDBError(RuntimeError):
    """A native SDK operation failed."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


_ENGINE = Path(__file__).with_name({
    "darwin": "libvector_db.1.dylib", "win32": "vector_db.dll",
}.get(sys.platform, "libvector_db.so.1"))


def _extension(library):
    # A custom SDK must own all its readers. Never pass a pointer from one
    # library to a different copy linked into the CPython module.
    explicit = library or os.environ.get("VDB_LIBRARY")
    if not _ENGINE.is_file():
        return None
    if explicit and (not os.path.isfile(explicit) or not _ENGINE.samefile(explicit)):
        return None
    try:
        native = import_module("._native", __name__)
    except ModuleNotFoundError as exc:
        if exc.name != f"{__name__}._native":
            raise
        return None
    native.VectorDBError = VectorDBError
    return native


@dataclass(frozen=True)
class DatabaseInfo:
    dimensions: int
    records: int


@dataclass(frozen=True)
class SearchHit:
    id: int
    squared_distance: float


@dataclass(frozen=True)
class DocumentHit:
    id: int
    tag: int
    squared_distance: float
    byte_start: int
    byte_end: int
    passage: str


@dataclass(frozen=True)
class CompactionStats:
    before_bytes: int
    after_bytes: int


class _Info(C.Structure):
    _fields_ = [("dimensions", C.c_size_t), ("records", C.c_size_t)]


class _Hit(C.Structure):
    _fields_ = [("id", C.c_uint64), ("squared_distance", C.c_double)]


# Native byte order and alignment, matching VdbResult in vector_db.h.
_HIT_ROW = Struct("@Qd")
_MAX_SIZE = C.c_size_t(-1).value


class _DocumentHit(C.Structure):
    _fields_ = [("id", C.c_uint64), ("tag", C.c_uint32), ("squared_distance", C.c_double),
                ("byte_start", C.c_size_t), ("byte_end", C.c_size_t), ("passage", C.c_char_p)]


class _CompactionStats(C.Structure):
    _fields_ = [("before_bytes", C.c_uint64), ("after_bytes", C.c_uint64)]


def _utf8(value: str) -> bytes:
    encoded = value.encode("utf-8")
    if b"\0" in encoded:
        raise ValueError("Text and paths cannot contain NUL")
    return encoded


def _uint(value, ctype, label):
    number = operator.index(value)
    if not 0 <= number < 1 << (C.sizeof(ctype) * 8):
        raise ValueError(f"{label} is out of range")
    return number


def _float_buffer(values):
    if type(values) is array and values.typecode == "f":
        return values
    if type(values) in (list, tuple):
        return array("f", values)
    try:
        view = values if type(values) is memoryview else memoryview(values)
    except TypeError:
        return array("f", values)
    if view.ndim != 1:
        raise ValueError("Expected one vector")
    return view if view.format == "f" and view.c_contiguous else array("f", values)


def _batch_vectors(
    vectors: Iterable[Iterable[float]] | memoryview, count: int
) -> tuple[array | memoryview, int]:
    # A list of float32 slices can be packed in one allocation. Validate
    # each shape first so two ragged rows cannot masquerade as a matrix.
    if type(vectors) in (list, tuple) and vectors and type(vectors[0]) is memoryview:
        width = len(vectors[0]) if vectors[0].ndim == 1 else 0
        if width and len(vectors) == count:
            for row in vectors:
                if (type(row) is not memoryview or row.ndim != 1 or row.format != "f"
                        or not row.c_contiguous or len(row) != width):
                    break
            else:
                return memoryview(bytearray().join(vectors)).cast("f"), width

    # Borrow aligned, contiguous row-major float32 matrices for the
    # synchronous call. Keep a strong buffer export until sync completes.
    try:
        view = None if type(vectors) in (list, tuple) else memoryview(vectors)
    except TypeError:
        view = None
    if view is not None and view.ndim == 2 and view.format == "f" and view.c_contiguous:
        if view.shape[0] != count or not view.shape[1]:
            raise ValueError("Expected one nonempty vector per ID")
        width = view.shape[1]
        flat = view.cast("B").cast("f")
        if flat.readonly or C.addressof(C.c_float.from_buffer(flat)) % C.alignment(C.c_float):
            aligned = array("f")
            aligned.frombytes(flat.cast("B"))
            flat = aligned
    else:
        flat = array("f")
        width = None
        for row in vectors:
            values = _float_buffer(row)
            if width is None:
                width = len(values)
            if len(values) != width or not width:
                raise ValueError("Expected equal, nonzero vector dimensions")
            if type(values) is memoryview:
                # _float_buffer returns only contiguous native float32 views or arrays.
                flat.frombytes(values.cast("B"))
            else:
                flat.extend(values)
        if not width or len(flat) != count * width:
            raise ValueError("Expected one vector per ID")
    return flat, width


def _batch_integers(code, values, label):
    # array checks the unsigned range while converting each integer.
    try:
        return array(code, iter(values))
    except OverflowError as exc:
        raise ValueError(f"{label} is out of range") from exc


def _vector(values):
    if type(values) is tuple or type(values) is list:
        values = array("f", values)
    if type(values) is array and values.typecode == "f":
        # A short copy costs less than exporting a pinned ctypes view.
        native = C.c_float * len(values)
        if len(values) <= 256:
            return native.from_buffer_copy(values)
        return native.from_buffer(values)
    try:
        view = memoryview(values)
    except TypeError:
        view = memoryview(array("f", values))
    if view.ndim != 1:
        raise ValueError("Expected one vector")
    if view.format != "f" or not view.c_contiguous:
        view = memoryview(array("f", values))
    native = C.c_float * len(view)
    if view.readonly or len(view) <= 256:
        return native.from_buffer_copy(view)
    buffer = native.from_buffer(view)
    return native.from_buffer_copy(view) if C.addressof(buffer) % C.alignment(C.c_float) else buffer


class _Library:
    def __init__(self, path):
        explicit = path or os.environ.get("VDB_LIBRARY")
        location = explicit or self._default_location()
        self.lib = C.CDLL(os.fspath(location))
        version = self._bind("abi_version", C.c_uint32)
        if version() != 1:
            raise RuntimeError("Expected Vector DB SDK ABI 1")
        self.message = self._bind("status_message", C.c_char_p, C.c_int32)
        self.create = self._bind("create", C.c_int32, C.c_char_p, C.c_size_t)
        self.add = self._bind("add", C.c_int32, C.c_char_p, C.c_uint64, C.c_uint32,
                              C.POINTER(C.c_float), C.c_size_t)
        if hasattr(self.lib, "vdb_sdk_writer_open"):
            self.writer_open = self._bind("writer_open", C.c_int32, C.c_char_p, C.POINTER(C.c_void_p))
            self.writer_close = self._bind("writer_close", None, C.c_void_p)
            self.writer_add = self._bind("writer_add", C.c_int32, C.c_void_p, C.c_uint64,
                                         C.c_uint32, C.POINTER(C.c_float), C.c_size_t)
        if hasattr(self.lib, "vdb_sdk_writer_add_batch"):
            self.writer_add_batch = self._bind("writer_add_batch", C.c_int32, C.c_void_p,
                C.POINTER(C.c_uint64), C.POINTER(C.c_uint32), C.POINTER(C.c_float),
                C.c_size_t, C.c_size_t)
        self.open = self._bind("open", C.c_int32, C.c_char_p, C.c_size_t, C.c_int32,
                               C.POINTER(C.c_void_p))
        if hasattr(self.lib, "vdb_sdk_inspect"):
            self.inspect = self._bind("inspect", C.c_int32, C.c_char_p, C.POINTER(_Info))
            self.search_batch = self._bind("search_batch", C.c_int32, C.c_void_p, C.POINTER(C.c_float),
                C.c_size_t, C.c_size_t, C.c_size_t, C.POINTER(C.c_uint32), C.POINTER(_Hit),
                C.POINTER(C.c_size_t))
        self.refresh = self._bind("refresh", C.c_int32, C.c_void_p)
        self.close = self._bind("close", None, C.c_void_p)
        self.info = self._bind("info", C.c_int32, C.c_void_p, C.POINTER(_Info))
        self.search = self._bind("search", C.c_int32, C.c_void_p, C.POINTER(C.c_float),
                                 C.c_size_t, C.c_size_t, C.POINTER(C.c_uint32),
                                 C.POINTER(_Hit), C.POINTER(C.c_size_t))

    @staticmethod
    def _default_location():
        native = Path(__file__).with_name("native")
        if native.is_dir():
            if sys.platform == "darwin":
                return native / "macos-universal" / _LIBRARY_NAME
            interpreter_platform = sysconfig.get_platform()
            target = {
                "win-amd64": "windows-x64",
                "linux-x86_64": "linux-x64-gnu",
                "linux-aarch64": "linux-arm64-gnu",
            }.get(interpreter_platform)
            if target is None:
                raise RuntimeError(f"This Vector DB SDK has no library for {interpreter_platform}")
            return native / target / _LIBRARY_NAME
        if _ENGINE.is_file():
            return _ENGINE
        bundled = Path(__file__).with_name(_LIBRARY_NAME)
        available = bundled if bundled.is_file() else _DEFAULT_LIBRARY
        return available if available.is_file() else _LIBRARY_NAME

    def _bind(self, name, result, *arguments):
        function = getattr(self.lib, f"vdb_sdk_{name}")
        function.restype = result
        function.argtypes = arguments
        return function

    def check(self, status):
        if status:
            raise VectorDBError(status, self.message(status).decode("utf-8"))


class _Writer:
    def __init__(self, sdk, path):
        self.handle = C.c_void_p()
        sdk.check(sdk.writer_open(path, C.byref(self.handle)))
        finalize(self, sdk.writer_close, self.handle)


class VectorDB:
    """Search a local vector file directly or reuse a read session."""

    def __init__(self, path: str | Path, *, library: str | Path | None = None) -> None:
        self.path = Path(path).expanduser().absolute()
        self._path = _utf8(str(self.path))
        self._native = _extension(library)
        self._sdk = None if self._native else _Library(library)
        self._writer = None
        self._direct = None
        self._direct_lock = RLock()

    @classmethod
    def open(cls, path: str | Path, *, dimensions: int | None = None,
             library: str | Path | None = None) -> VectorDB:
        """Open a store. Supply dimensions to create a missing file or check its width."""
        if dimensions is not None:
            dimensions = _uint(dimensions, C.c_size_t, "dimensions")
            if dimensions == 0:
                raise ValueError("dimensions must be positive")
        db = cls(path, library=library)
        if not db.path.exists():
            if dimensions is None:
                raise ValueError("dimensions are required to create a vector store")
            try:
                db.create(dimensions=dimensions)
                return db
            except VectorDBError as error:
                if error.status != 9:
                    raise
        actual = db.info.dimensions
        if dimensions is not None and actual != dimensions:
            raise ValueError(f"Store has {actual} dimensions, requested {dimensions}")
        return db

    open_or_create = open

    @property
    def info(self) -> DatabaseInfo:
        """Return validated dimensions and row count without loading vectors."""
        if self._native and hasattr(self._native, "inspect"):
            return DatabaseInfo(*self._native.inspect(self._path))
        if hasattr(self._sdk, "inspect"):
            info = _Info()
            self._sdk.check(self._sdk.inspect(self._path, C.byref(info)))
            return DatabaseInfo(info.dimensions, info.records)
        with self.read_session() as reader:
            return reader.info

    def _current(self):
        if self._direct is None:
            self._direct = self.read_session()
        else:
            self._direct.refresh()
        return self._direct

    def search(self, vector, *, k: int = 5, tag: int | None = None) -> list[SearchHit]:
        """Search the latest committed rows, reusing the cached exact snapshot when current."""
        with self._direct_lock:
            return self._current().search(vector, k=k, tag=tag)

    def search_batch(self, queries, *, k: int = 5, tag: int | None = None) -> list[list[SearchHit]]:
        """Run all queries against one fresh exact snapshot."""
        with self._direct_lock:
            return self._current().search_batch(queries, k=k, tag=tag)

    def __enter__(self) -> VectorDB:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        """Release the cached reader and writer. Independent sessions stay open."""
        with self._direct_lock:
            if self._direct is not None:
                self._direct.close()
                self._direct = None
        self.close_writer()

    def close_writer(self) -> None:
        """Release the cached ID table. The next add opens a new writer."""
        self._writer = None

    def create(self, *, dimensions: int) -> None:
        dimensions = _uint(dimensions, C.c_size_t, "dimensions")
        if self._native:
            return self._native.create(self._path, dimensions)
        self._sdk.check(self._sdk.create(self._path, dimensions))

    def add(self, id: int, vector, *, tag: int = 0) -> None:
        id = _uint(id, C.c_uint64, "id")
        tag = _uint(tag, C.c_uint32, "tag")
        if self._native:
            writer = self._writer
            if writer is None:
                writer = self._writer = getattr(self._native, "writer", bytes)(self._path)
            return self._native.add(writer, id, tag, _float_buffer(vector))
        values = _vector(vector)
        if hasattr(self._sdk, "writer_open"):
            writer = self._writer
            if writer is None:
                writer = self._writer = _Writer(self._sdk, self._path)
            self._sdk.check(self._sdk.writer_add(writer.handle, id, tag, values, len(values)))
        else:
            self._sdk.check(self._sdk.add(self._path, id, tag, values, len(values)))

    def add_batch(self, ids, vectors, *, tags=None) -> None:
        """Sync a nonempty group once. An I/O error may leave a complete prefix."""
        keys = _batch_integers("Q", ids, "id")
        count = len(keys)
        labels = (array("I", [0]) * count if tags is None else
                  _batch_integers("I", tags, "tag"))
        if not count or len(labels) != count:
            raise ValueError("Expected one tag per ID and at least one ID")
        flat, width = _batch_vectors(vectors, count)
        writer = self._writer
        if self._native and hasattr(self._native, "add_batch"):
            if writer is None:
                writer = self._writer = self._native.writer(self._path)
            return self._native.add_batch(writer, keys, labels, flat)
        if not hasattr(self._sdk, "writer_add_batch"):
            raise RuntimeError("Batch writes require a newer Vector DB engine")
        if writer is None:
            writer = self._writer = _Writer(self._sdk, self._path)
        self._sdk.check(self._sdk.writer_add_batch(writer.handle,
            (C.c_uint64 * count).from_buffer(keys), (C.c_uint32 * count).from_buffer(labels),
            (C.c_float * len(flat)).from_buffer(flat), count, width))

    def read_session(self, *, ef: int = 0, reorder_graph: bool = False,
                     filter_fallback: bool = False) -> ReadSession:
        """With positive ef, filter_fallback scans this snapshot if a tagged search underfills k."""
        ef = _uint(ef, C.c_size_t, "ef")
        return ReadSession(self, ef, reorder_graph, filter_fallback)


class ReadSession:
    """Keep one native read snapshot and search workspace open."""

    def __init__(self, database: VectorDB, ef: int, reorder_graph: bool,
                 filter_fallback: bool = False) -> None:
        if not isinstance(reorder_graph, bool) or not isinstance(filter_fallback, bool):
            raise TypeError("Expected boolean reader flags")
        flags = int(reorder_graph) | (int(filter_fallback) << 1)
        self._sdk = database._sdk
        self._lock = Lock()
        self._native = database._native
        self._decode_hits = getattr(self._native, "decode_hits", None)
        if self._native:
            self._reader = self._native.open(database._path, ef, flags)
            return
        self._reader = C.c_void_p()
        self._sdk.check(self._sdk.open(database._path, ef, flags, C.byref(self._reader)))
        self._finalize = finalize(self, self._sdk.close, self._reader)

        self._capacity = 0
        self._count = C.c_size_t()
        self._written = C.byref(self._count)

    def _check_open(self) -> None:
        if self._reader is None:
            raise RuntimeError("The read session is closed")

    def _info(self) -> _Info:
        self._check_open()
        info = _Info()
        self._sdk.check(self._sdk.info(self._reader, C.byref(info)))
        return info

    @property
    def info(self) -> DatabaseInfo:
        with self._lock:
            if self._native:
                self._check_open()
                return DatabaseInfo(*self._native.info(self._reader, False))
            info = self._info()
            return DatabaseInfo(info.dimensions, info.records)

    def search(self, vector, *, k: int = 5, tag: int | None = None) -> list[SearchHit]:
        return self._decode(self._search_rows(vector, k, tag))

    def search_batch(self, queries, *, k: int = 5, tag: int | None = None) -> list[list[SearchHit]]:
        """Return ordered hits per query using this reader's exact or HNSW settings."""
        k = _uint(k, C.c_size_t, "k")
        if not k:
            raise ValueError("k must be positive")
        if tag is not None:
            tag = _uint(tag, C.c_uint32, "tag")
        if not hasattr(queries, "__len__"):
            queries = list(queries)
        count = len(queries)
        if not count:
            with self._lock:
                self._check_open()
            return []
        flat, width = _batch_vectors(queries, count)
        with self._lock:
            self._check_open()
            if self._native:
                rows = self._native.search_batch(self._reader, flat, count, min(k, sys.maxsize),
                                                 -1 if tag is None else tag)
            else:
                k = min(k, max(1, self._info().records))
                counts = (C.c_size_t * count)()
                hits = (_Hit * (count * k))()
                predicate = None if tag is None else C.byref(C.c_uint32(tag))
                self._sdk.check(self._sdk.search_batch(self._reader, _vector(flat), count, width,
                                                       k, predicate, hits, counts))
                buf = memoryview(hits).cast("B")
                rows = [bytes(buf[i*k*_HIT_ROW.size:(i*k+n)*_HIT_ROW.size])
                        for i, n in enumerate(counts)]
        return [self._decode(row) for row in rows]

    def _decode(self, rows):
        # Decode the detached snapshot outside the lock. Keep the Python
        # path for ctypes and older extension builds.
        if self._decode_hits is not None:
            return self._decode_hits(rows, object.__new__, (SearchHit,), "id", "squared_distance")
        allocate = object.__new__
        hits = []
        for record_id, distance in _HIT_ROW.iter_unpack(rows):
            hit = allocate(SearchHit)
            fields = hit.__dict__
            fields["id"] = record_id
            fields["squared_distance"] = distance
            hits.append(hit)
        return hits

    def search_pairs(self, vector, *, k: int = 5, tag: int | None = None) -> list[tuple[int, float]]:
        """Return ordered (id, squared_distance) pairs without constructing SearchHit objects."""
        return list(_HIT_ROW.iter_unpack(self._search_rows(vector, k, tag)))

    def _search_rows(self, vector, k, tag) -> bytes:
        limit = k if type(k) is int else operator.index(k)
        if not 0 <= limit <= _MAX_SIZE:
            raise ValueError("k is out of range")
        if limit == 0:
            raise ValueError("k must be positive")
        if tag is not None:
            tag = _uint(tag, C.c_uint32, "tag")
        if self._native:
            values = _float_buffer(vector)
            with self._lock:
                self._check_open()
                return self._native.search(self._reader, values, limit, tag)
        values = _vector(vector)
        predicate = None if tag is None else C.byref(C.c_uint32(tag))
        with self._lock:
            self._check_open()
            if limit > self._capacity:
                # Clamp oversized requests before allocating. A refresh may
                # change the record count, so only reuse the buffer capacity.
                limit = min(limit, max(1, self._info().records))
                if limit > self._capacity:
                    results = (_Hit * limit)()
                    self._rows = memoryview(results).cast("B")
                    self._results = results
                    self._capacity = limit
            status = self._sdk.search(self._reader, values, len(values), limit,
                                      predicate, self._results, self._written)
            if status:
                self._sdk.check(status)
            # Detach the populated prefix before another thread reuses it.
            count = self._count.value
            if count == self._capacity:
                rows = bytes(self._results)
            else:
                rows = self._rows[:count * _HIT_ROW.size].tobytes()
        return rows

    def refresh(self) -> DatabaseInfo:
        with self._lock:
            self._check_open()
            if self._native:
                return DatabaseInfo(*self._native.info(self._reader, True))
            self._sdk.check(self._sdk.refresh(self._reader))
            info = self._info()
            return DatabaseInfo(info.dimensions, info.records)

    def close(self) -> None:
        with self._lock:
            if not self._native:
                self._finalize()
                self._rows = None
                self._results = None
            self._reader = None

    def __enter__(self) -> ReadSession:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


class DocumentCollection:
    """Editable local collection using the SDK's built-in Blink-8M model."""

    def __init__(self, path: str | Path, *, library: str | Path | None = None,
                 chunk_tokens: int | None = None) -> None:
        self.path = Path(path).expanduser().absolute()
        tokens = 0 if chunk_tokens is None else _uint(chunk_tokens, C.c_size_t, "chunk_tokens")
        if chunk_tokens is not None and tokens == 0:
            raise ValueError("chunk_tokens must be positive")
        self._sdk = _Library(library)
        self._lock = Lock()
        self._handle = C.c_void_p()

        def bind(name, result, *arguments):
            function = getattr(self._sdk.lib, f"vdb_collection_{name}")
            function.restype = result
            function.argtypes = arguments
            return function

        open_collection = bind("open", C.c_int32, C.c_char_p, C.c_size_t, C.POINTER(C.c_void_p))
        close_collection = bind("close", None, C.c_void_p)
        self._upsert = bind("upsert", C.c_int32, C.c_void_p, C.c_uint64, C.c_uint32, C.c_char_p)
        self._delete = bind("delete", C.c_int32, C.c_void_p, C.c_uint64)
        self._compact = bind("compact", C.c_int32, C.c_void_p, C.POINTER(_CompactionStats))
        self._set_auto_compaction = bind("set_auto_compaction", C.c_int32, C.c_void_p, C.c_uint64)
        self._search = bind("search", C.c_int32, C.c_void_p, C.c_char_p, C.c_size_t,
                            C.POINTER(C.c_uint32), C.POINTER(C.POINTER(_DocumentHit)), C.POINTER(C.c_size_t))
        self._free_results = bind("results_free", None, C.POINTER(_DocumentHit), C.c_size_t)
        self._sdk.check(open_collection(_utf8(str(self.path)), tokens, C.byref(self._handle)))
        self._finalize = finalize(self, close_collection, self._handle)

    @classmethod
    def open(cls, path: str | Path, *, chunk_tokens: int = 128,
             library: str | Path | None = None) -> DocumentCollection:
        """Open a collection. Only new files use the supplied passage limit."""
        chunk_tokens = _uint(chunk_tokens, C.c_size_t, "chunk_tokens")
        if not chunk_tokens:
            raise ValueError("chunk_tokens must be positive")
        file = Path(path).expanduser().absolute()
        if not file.exists():
            try:
                return cls.create(file, chunk_tokens=chunk_tokens, library=library)
            except VectorDBError as error:
                # Another process may have won the exclusive create.
                if error.status != 9:
                    raise
        return cls(file, library=library)

    open_or_create = open

    @classmethod
    def create(cls, path: str | Path, *, chunk_tokens: int = 128,
               library: str | Path | None = None) -> DocumentCollection:
        return cls(path, chunk_tokens=_uint(chunk_tokens, C.c_size_t, "chunk_tokens"), library=library)

    def _require_open(self) -> None:
        if not self._finalize.alive:
            raise RuntimeError("The document collection is closed")

    def upsert(self, id: int, text: str, *, tag: int = 0) -> None:
        id = _uint(id, C.c_uint64, "id")
        tag = _uint(tag, C.c_uint32, "tag")
        with self._lock:
            self._require_open()
            self._sdk.check(self._upsert(self._handle, id, tag, _utf8(text)))

    def delete(self, id: int) -> None:
        id = _uint(id, C.c_uint64, "id")
        with self._lock:
            self._require_open()
            self._sdk.check(self._delete(self._handle, id))

    def compact(self) -> CompactionStats:
        """Reclaim history and return the collection size before and after."""
        stats = _CompactionStats()
        with self._lock:
            self._require_open()
            self._sdk.check(self._compact(self._handle, C.byref(stats)))
        return CompactionStats(stats.before_bytes, stats.after_bytes)

    def set_auto_compaction(self, min_obsolete_bytes: int) -> None:
        """Configure the minimum obsolete bytes on this handle. Zero disables it."""
        minimum = _uint(min_obsolete_bytes, C.c_uint64, "min_obsolete_bytes")
        with self._lock:
            self._require_open()
            self._sdk.check(self._set_auto_compaction(self._handle, minimum))

    def search(self, query: str, *, k: int = 5, tag: int | None = None) -> list[DocumentHit]:
        limit = _uint(k, C.c_size_t, "k")
        if limit == 0:
            raise ValueError("k must be positive")
        predicate = None if tag is None else C.byref(C.c_uint32(_uint(tag, C.c_uint32, "tag")))
        hits = C.POINTER(_DocumentHit)()
        count = C.c_size_t()
        with self._lock:
            self._require_open()
            self._sdk.check(self._search(self._handle, _utf8(query), limit, predicate,
                                         C.byref(hits), C.byref(count)))
        try:
            return [DocumentHit(hit.id, hit.tag, hit.squared_distance, hit.byte_start, hit.byte_end,
                                hit.passage.decode("utf-8")) for hit in hits[:count.value]]
        finally:
            self._free_results(hits, count.value)

    def close(self) -> None:
        with self._lock:
            self._finalize()

    def __enter__(self) -> DocumentCollection:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()
