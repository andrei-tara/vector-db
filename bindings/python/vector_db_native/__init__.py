"""In-process Python bindings for the Vector DB C SDK."""

from __future__ import annotations

from array import array
import ctypes as C
from dataclasses import dataclass
import operator
import os
from pathlib import Path
import sys
from threading import Lock
from weakref import finalize

__all__ = ["DatabaseInfo", "ReadSession", "SearchHit", "VectorDB", "VectorDBError"]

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


class _Info(C.Structure):
    _fields_ = [("dimensions", C.c_size_t), ("records", C.c_size_t)]


class _Hit(C.Structure):
    _fields_ = [("id", C.c_uint64), ("squared_distance", C.c_double)]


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
        bundled = Path(__file__).with_name(_LIBRARY_NAME)
        available = bundled if bundled.is_file() else _DEFAULT_LIBRARY
        location = explicit or (available if available.is_file() else _LIBRARY_NAME)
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
        self._path = str(self.path).encode("utf-8")
        if b"\0" in self._path:
            raise ValueError("The database path contains a null byte")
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
