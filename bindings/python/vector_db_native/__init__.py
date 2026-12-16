"""In-process Python bindings for the Vector DB C SDK."""

from __future__ import annotations

from array import array
import ctypes as C
from dataclasses import dataclass
import operator
import os
from pathlib import Path
import sys
import sysconfig
from threading import Lock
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


def _vector(values):
    try:
        view = memoryview(values)
    except TypeError:
        view = memoryview(array("f", values))
    if view.ndim != 1:
        raise ValueError("Expected one vector")
    if view.format != "f" or not view.c_contiguous:
        view = memoryview(array("f", values))
    native = C.c_float * len(view)
    if view.readonly:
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
        self.open = self._bind("open", C.c_int32, C.c_char_p, C.c_size_t, C.c_int32,
                               C.POINTER(C.c_void_p))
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


class VectorDB:
    """A local Vector DB file. Open a read session to query a snapshot."""

    def __init__(self, path: str | Path, *, library: str | Path | None = None) -> None:
        self.path = Path(path).expanduser().absolute()
        self._path = _utf8(str(self.path))
        self._sdk = _Library(library)

    def create(self, *, dimensions: int) -> None:
        self._sdk.check(self._sdk.create(self._path, _uint(dimensions, C.c_size_t, "dimensions")))

    def add(self, id: int, vector, *, tag: int = 0) -> None:
        id = _uint(id, C.c_uint64, "id")
        tag = _uint(tag, C.c_uint32, "tag")
        values = _vector(vector)
        self._sdk.check(self._sdk.add(self._path, id, tag, values, len(values)))

    def read_session(self, *, ef: int = 0, reorder_graph: bool = False) -> ReadSession:
        ef = _uint(ef, C.c_size_t, "ef")
        return ReadSession(self, ef, reorder_graph)


class ReadSession:
    """Keep one native read snapshot and search workspace open."""

    def __init__(self, database: VectorDB, ef: int, reorder_graph: bool) -> None:
        self._sdk = database._sdk
        self._lock = Lock()
        self._reader = C.c_void_p()
        self._sdk.check(self._sdk.open(database._path, ef, int(reorder_graph), C.byref(self._reader)))
        self._finalize = finalize(self, self._sdk.close, self._reader)

    def _info(self) -> _Info:
        if not self._finalize.alive:
            raise RuntimeError("The read session is closed")
        info = _Info()
        self._sdk.check(self._sdk.info(self._reader, C.byref(info)))
        return info

    @property
    def info(self) -> DatabaseInfo:
        with self._lock:
            info = self._info()
            return DatabaseInfo(info.dimensions, info.records)

    def search(self, vector, *, k: int = 5, tag: int | None = None) -> list[SearchHit]:
        values = _vector(vector)
        limit = _uint(k, C.c_size_t, "k")
        if limit == 0:
            raise ValueError("k must be positive")
        predicate = None if tag is None else C.byref(C.c_uint32(_uint(tag, C.c_uint32, "tag")))
        with self._lock:
            info = self._info()
            limit = min(limit, max(1, info.records))
            results = (_Hit * limit)()
            count = C.c_size_t()
            self._sdk.check(self._sdk.search(self._reader, values, len(values), limit,
                                             predicate, results, C.byref(count)))
        return [SearchHit(hit.id, hit.squared_distance) for hit in results[:count.value]]

    def refresh(self) -> DatabaseInfo:
        with self._lock:
            self._info()
            self._sdk.check(self._sdk.refresh(self._reader))
            info = self._info()
            return DatabaseInfo(info.dimensions, info.records)

    def close(self) -> None:
        with self._lock:
            self._finalize()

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
