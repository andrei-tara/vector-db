# Build and use Vector DB

This guide covers the vector store, batch search, and persistent HNSW sessions. Start with a [release package](quickstart.md#download-vector-db) or build from source. For text input, see [native text search](native-text-search.md) or the [embedded SDK](sdk.md).

## Build and test

Install CMake 3.20 or newer and a C17 compiler. Use
GCC or Clang on Linux or macOS, and Visual Studio 2022 with the Desktop
development with C++ workload on Windows.

Run from the repository root:

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
```

The executable is `build/vector-db.exe` on Windows and `build/vector-db`
on Linux and macOS. A Makefile is also available on Linux and macOS with `make`.
Vector commands run without a model file. On Windows, macOS, and Linux, CMake checks the vendored Blink-8M model and links it into the SDK. [Embed the model in the CLI](native-text-search.md#build-with-embedded-blink-8m) to enable `--builtin` there as well.

To run the integration tests, install Python 3.10 or newer and enable testing:

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
```

On Linux and macOS, `make test` checks the CLI and C document search. SDK cases may be skipped. Use `make test-full` with CMake 3.26+, CPython 3.11+ development headers and Node.js headers to build all native bindings, run CTest and check the benchmark and release tools.

## Command line

This example uses a temporary directory. When running an extracted release, use its executable path in the commands. For PowerShell, use `./build/vector-db.exe` for a source build and set
`$db = Join-Path $env:TEMP ("vectors-" + [guid]::NewGuid() + ".vdb")`.

```sh
vector_db_dir="$(mktemp -d)"
db="$vector_db_dir/vectors.vdb"
./build/vector-db init "$db" 3
./build/vector-db add "$db" 101 7 '1,0,0'
./build/vector-db add "$db" 102 8 '0,1,0'
./build/vector-db add "$db" 103 7 '2,0,0'
./build/vector-db search "$db" 2 '1,0,0' --tag 7
./build/vector-db search "$db" 2 '1,0,0' --tag 7 --ef 32
```

Both searches return IDs 101 and 103 at squared L2 distances 0 and 1.
Each result is one tab-separated line. `--tag` requires an exact integer
tag match. Search defaults to exact. Set `--ef` for HNSW or `--policy` for a
calibrated choice. With `--policy`, add `--explain` to display the route,
eligible count, bucket, and breadth on stderr.

For batch search, pass `-` as the query and send one CSV vector per line.
The process opens the file once and reuses the graph for HNSW queries.
Blank lines separate result sets.

```sh
printf '1,0,0\n2,0,0\n' | ./build/vector-db search "$db" 2 - --tag 7 --ef 32
```

Use `vector-db --help` for command syntax.

Use `embed` to turn text into a 256-dimensional CSV vector and `search-docs`
to chunk, embed, and search UTF-8 files from the C CLI. Use `index-docs` to
save the document index and `search-doc-index` to query it again.
[Native text search](native-text-search.md)

## Python adapter

For in-process search, install the [Python SDK](quickstart.md#python) and
import `vector_db`. The examples below use the standard-library
[CLI adapter](../bindings/python/vector_db_cli.py), which runs the executable
as a subprocess. Run them from the repository root so Python can import
`bindings.python.vector_db_cli`. The adapter defaults to `build/vector-db`
(`build/vector-db.exe` on Windows).

Reopen a file with a new `VectorDB(path)` instance.
Call `create(dimensions=...)` only when creating the file. Keep source
documents in your application and resolve the returned IDs to their text.
Use the same embedding model for the stored vectors and the queries.

For a file named `docs.vdb` that already contains three-dimensional vectors:

```python
from bindings.python.vector_db_cli import VectorDB

db = VectorDB("docs.vdb")
hits = db.search_many([[1, 0, 0], [2, 0, 0]], k=2, tag=7, ef=64)
print([[hit.id for hit in query] for query in hits])
```

For a different executable, pass `binary=` or set `VECTOR_DB_BIN`.
Use `search_many` when several queries share a tag and search settings.
Each `add`, `info`, and `search` call starts its own process. See the
[local RAG tutorial](local-rag.md) for real embeddings and passages.

## Repeated queries in a read session

Use `read_session` when queries arrive one at a time. It starts one process,
loads a consistent snapshot, and loads or builds the graph if HNSW is selected.
The database releases the file lock after loading the snapshot, so
another process can append while a session is open. An open session sees its
original snapshot until `refresh()` succeeds. Use the context manager to
release its resources.

```python
from bindings.python.vector_db_cli import VectorDB

db = VectorDB("docs.vdb")
with db.read_session(k=2, tag=7, ef=64) as reader:
    print(reader.info)
    print(reader.search([1, 0, 0]))
    print(reader.search([2, 0, 0]))
    reader.refresh()  # Reload records and validate the graph for future queries.
```

Set `k`, `tag`, and either `ef` or `policy` when opening the session. These
options apply to each query. In Python, `VectorDB(timeout=...)` bounds startup
and each request. A timeout closes the worker. A rejected query or a refresh
that encounters an invalid database keeps the previous snapshot.

The CLI also provides `vector-db session FILE K` for callers that manage
their own process. It reads a CSV vector or `refresh` per input line and
exits at EOF. A tab-separated `ready` line reports dimensions and record count
at startup and after refresh. Each `hits` line reports a result count and is
followed by that many ordinary hit rows. An `error` line reports a rejected
request. Responses are flushed after every command.

## Reopen an HNSW index

The first HNSW search creates a `FILE.hnsw` sidecar when the database directory
is writable. Later HNSW searches and read sessions load the graph when the
sidecar matches the current log. After an append, the next HNSW open or
session refresh verifies the cached graph against the earlier log prefix and
inserts the new rows. If verification fails, it builds a fresh graph. You can
delete the sidecar to force a rebuild. Exact search needs only the database file.

With a calibrated `--policy` that selects HNSW, `--explain` prints the cache
result on stderr. `extended=N` reports how many rows were inserted into an
existing graph. A version 1 sidecar can be reused and upgraded on a full match.
See [measured startup times](performance.md#hnsw-cache-startup-benchmark).

For repeated HNSW queries, `--reorder-graph` groups neighboring graph rows
and vectors in memory when opening or refreshing a snapshot. It works with
`--ef` or a `--policy` that selects HNSW. The first such open saves the
graph and vectors to `FILE.hnsw.layout` when the directory is writable.
Later opens reuse the layout if it matches the log and map it read-only
when supported. After an append the CLI can regenerate the layout. SDK
readers can also [extend a live graph](architecture.md#shared-snapshots-and-refresh)
and defer saving the layout. `--explain` reports `layout_cache` and, on a hit, `layout_storage`
when the policy selects HNSW.

```sh
./build/vector-db session "$db" 2 --ef 32 --reorder-graph
```

[DEEP10M layout and reopen benchmarks](performance.md#hnsw-row-locality-on-deep10m)
