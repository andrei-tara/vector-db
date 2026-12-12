"""Python adapter for the local vector-db executable."""

from __future__ import annotations

import math
import os
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import SupportsFloat


_BINARY_NAME = "vector-db.exe" if os.name == "nt" else "vector-db"
_DEFAULT_BINARY = Path(__file__).resolve().parent / "build" / _BINARY_NAME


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
        if ef is not None and policy is not None:
            raise ValueError("Set either ef or policy.")
        arguments = [str(k), "-"]
        if tag is not None:
            arguments.extend(("--tag", str(tag)))
        if ef is not None:
            arguments.extend(("--ef", str(ef)))
        if policy is not None:
            arguments.extend(("--policy", str(Path(policy).expanduser())))

        queries = [_vector_csv(vector) for vector in vectors]
        if not queries:
            return []
        output = self._run("search", *arguments, input_text="\n".join(queries) + "\n")

        groups: list[list[SearchHit]] = []
        hits: list[SearchHit] = []
        try:
            for line in output.splitlines():
                if line:
                    id, distance = line.split("\t")
                    hits.append(SearchHit(id=int(id), squared_distance=float(distance)))
                else:
                    groups.append(hits)
                    hits = []
        except ValueError as error:
            raise VectorDBError("Unexpected search response from vector-db.") from error
        if hits or len(groups) != len(queries):
            raise VectorDBError("The engine returned an incomplete batch response.")
        return groups
