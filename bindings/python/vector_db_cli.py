"""Python adapter for the local vector-db executable."""

from __future__ import annotations

import math
import os
import subprocess
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryFile
from threading import Lock
from typing import SupportsFloat


_BINARY_NAME = "vector-db.exe" if os.name == "nt" else "vector-db"
_DEFAULT_BINARY = Path(__file__).resolve().parents[2] / "build" / _BINARY_NAME


class VectorDBError(RuntimeError):
    """The native engine failed or returned an unexpected response."""


@dataclass(frozen=True, slots=True, kw_only=True)
class DatabaseInfo:
    dimensions: int
    records: int


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchHit:
    id: int
    squared_distance: float


def _vector_csv(vector: Iterable[SupportsFloat]) -> str:
    values = [float(component) for component in vector]
    if not values or not all(map(math.isfinite, values)):
        raise ValueError("Expected a nonempty vector with finite components.")
    return ",".join(map(str, values))


def _search_flags(tag: int | None, ef: int | None, policy: str | Path | None) -> list[str]:
    if ef is not None and policy is not None:
        raise ValueError("Set either ef or policy.")
    flags = []
    if tag is not None:
        flags.extend(("--tag", str(tag)))
    if ef is not None:
        flags.extend(("--ef", str(ef)))
    if policy is not None:
        flags.extend(("--policy", str(Path(policy).expanduser())))
    return flags


def _parse_hit(line: str) -> SearchHit:
    id, distance = line.split("\t")
    return SearchHit(id=int(id), squared_distance=float(distance))


class VectorDB:
    """Create, add to, and query one vector database file."""

    def __init__(
        self,
        path: str | Path,
        *,
        binary: str | Path | None = None,
        timeout: float | None = 30,
    ) -> None:
        self.path = Path(path).expanduser().absolute()
        self.binary = Path(binary or os.environ.get("VECTOR_DB_BIN") or _DEFAULT_BINARY)
        self.binary = self.binary.expanduser().absolute()
        self.timeout = timeout

    def _run(self, command: str, *arguments: str, input_text: str | None = None) -> str:
        try:
            result = subprocess.run(
                [str(self.binary), command, str(self.path), *arguments],
                input=input_text,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise VectorDBError(f"{command} timed out after {self.timeout} seconds.") from error
        except OSError as error:
            raise VectorDBError(f"Could not start {self.binary}. {error}") from error
        if result.returncode:
            detail = result.stderr.strip() or f"Exit status {result.returncode}."
            raise VectorDBError(f"{command} failed. {detail}")
        return result.stdout

    def create(self, *, dimensions: int) -> None:
        """Create an empty database. An existing file is preserved."""
        self._run("init", str(dimensions))

    def info(self) -> DatabaseInfo:
        """Read the vector dimensions and record count."""
        try:
            dimensions, records = self._run("info").splitlines()
            name, _, dimension_value = dimensions.partition("=")
            field, _, record_value = records.partition("=")
            if name != "dimensions" or field != "records":
                raise ValueError("Unexpected info fields")
            return DatabaseInfo(dimensions=int(dimension_value), records=int(record_value))
        except ValueError as error:
            raise VectorDBError("Unexpected info response from vector-db.") from error

    def add(self, id: int, vector: Iterable[SupportsFloat], *, tag: int = 0) -> None:
        """Append an embedding and its integer ID and tag."""
        self._run("add", str(id), str(tag), _vector_csv(vector))

    def search(
        self,
        vector: Iterable[SupportsFloat],
        *,
        k: int = 5,
        tag: int | None = None,
        ef: int | None = None,
        policy: str | Path | None = None,
    ) -> list[SearchHit]:
        """Return nearest vectors in ascending squared-distance order."""
        return self.search_many((vector,), k=k, tag=tag, ef=ef, policy=policy)[0]

    def search_many(
        self,
        vectors: Iterable[Iterable[SupportsFloat]],
        *,
        k: int = 5,
        tag: int | None = None,
        ef: int | None = None,
        policy: str | Path | None = None,
    ) -> list[list[SearchHit]]:
        """Run a batch with shared search options and one native process."""
        arguments = [str(k), "-", *_search_flags(tag, ef, policy)]
        queries = [_vector_csv(vector) for vector in vectors]
        if not queries:
            return []
        output = self._run("search", *arguments, input_text="\n".join(queries) + "\n")

        groups: list[list[SearchHit]] = []
        hits: list[SearchHit] = []
        try:
            for line in output.splitlines():
                if line:
                    hits.append(_parse_hit(line))
                else:
                    groups.append(hits)
                    hits = []
        except ValueError as error:
            raise VectorDBError("Unexpected search response from vector-db.") from error
        if hits or len(groups) != len(queries):
            raise VectorDBError("The engine returned an incomplete batch response.")
        return groups

    def read_session(
        self,
        *,
        k: int = 5,
        tag: int | None = None,
        ef: int | None = None,
        policy: str | Path | None = None,
    ) -> ReadSession:
        """Open a read snapshot for repeated queries with shared search options."""
        return ReadSession(self, k, _search_flags(tag, ef, policy))


class _SessionCommandError(Exception):
    """The engine rejected a request and kept its current snapshot."""


class ReadSession:
    """Reuse one native process and read snapshot. Use as a context manager."""

    def __init__(self, database: VectorDB, k: int, flags: list[str]) -> None:
        self._k = k
        self._timeout = database.timeout
        self._lock = Lock()
        self._closed = False
        self._stderr = TemporaryFile()
        try:
            self._process = subprocess.Popen(
                [str(database.binary), "session", str(database.path), str(k), *flags],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._stderr,
                encoding="utf-8", errors="replace",
            )
        except OSError as error:
            self._stderr.close()
            raise VectorDBError(f"Could not start {database.binary}. {error}") from error
        # A worker keeps pipe reads and writes interruptible by a timeout on Windows too.
        self._worker = ThreadPoolExecutor(max_workers=1)
        try:
            self._info = self._request(None, "ready")
        except BaseException:
            self._shutdown(force=True)
            raise

    @property
    def info(self) -> DatabaseInfo:
        """The dimensions and record count of this snapshot."""
        return self._info

    def search(self, vector: Iterable[SupportsFloat]) -> list[SearchHit]:
        """Run one query against the current snapshot."""
        query = _vector_csv(vector)
        with self._lock:
            return self._request(query, "hits")

    def refresh(self) -> DatabaseInfo:
        """Reload the database and report the new snapshot metadata."""
        with self._lock:
            self._info = self._request("refresh", "ready")
            return self._info

    def close(self) -> None:
        """Close the worker and release the snapshot. Safe to call twice."""
        with self._lock:
            self._shutdown(force=False)

    def __enter__(self) -> ReadSession:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _readline(self) -> str:
        line = self._process.stdout.readline()
        if not line.endswith("\n"):
            raise EOFError("Incomplete session response.")
        return line.rstrip("\n")

    def _exchange(self, request: str | None, expected: str) -> DatabaseInfo | list[SearchHit]:
        if request is not None:
            self._process.stdin.write(request + "\n")
            self._process.stdin.flush()
        kind, *fields = self._readline().split("\t")
        if kind == "error" and len(fields) == 1:
            raise _SessionCommandError(fields[0])
        if kind == expected == "ready" and len(fields) == 2:
            dimensions, records = map(int, fields)
            if dimensions > 0 and records >= 0:
                return DatabaseInfo(dimensions=dimensions, records=records)
        if kind == expected == "hits" and len(fields) == 1:
            count = int(fields[0])
            if 0 <= count <= self._k:
                return [_parse_hit(self._readline()) for _ in range(count)]
        raise ValueError("Unexpected session response.")

    def _detail(self, error: Exception) -> str:
        # The response is complete or the transport failed, so no request is in flight.
        length = os.fstat(self._stderr.fileno()).st_size
        self._stderr.seek(max(0, length - 4096))
        detail = self._stderr.read().decode("utf-8", errors="replace").strip()
        self._stderr.seek(0)
        self._stderr.truncate()
        return detail or str(error)

    def _request(self, request: str | None, expected: str):
        if self._closed:
            raise VectorDBError("Read session is closed.")
        try:
            return self._worker.submit(self._exchange, request, expected).result(self._timeout)
        except _SessionCommandError as error:
            raise VectorDBError(self._detail(error)) from error
        except FutureTimeoutError as error:
            self._shutdown(force=True)
            raise VectorDBError(f"Read session timed out after {self._timeout} seconds.") from error
        except (OSError, EOFError, ValueError) as error:
            detail = self._detail(error)
            self._shutdown(force=True)
            raise VectorDBError(f"Read session failed. {detail}") from error
        except BaseException:
            self._shutdown(force=True)
            raise

    def _shutdown(self, *, force: bool) -> None:
        if self._closed:
            return
        self._closed = True
        if not force:
            with suppress(OSError):
                self._process.stdin.close()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                force = True
        if force:
            self._process.kill()
            self._process.wait()
        self._worker.shutdown()
        with suppress(OSError):
            self._process.stdin.close()
        self._process.stdout.close()
        self._stderr.close()
