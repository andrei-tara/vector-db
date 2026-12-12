# Build and use Vector DB

## Build and test

Install CMake 3.20 or newer, Python 3.10 or newer, and a C17 compiler. Use
GCC or Clang on Linux or macOS, and Visual Studio 2022 with the Desktop
development with C++ workload on Windows.

Run from the repository root:

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
```

The executable is `build/vector-db.exe` on Windows and `build/vector-db`
on Linux and macOS. For a C-only build, configure with `-DBUILD_TESTING=OFF`.
A Makefile is also available on Linux and macOS with `make` and `make test`.

## Command line

This example uses a temporary directory. For PowerShell, use
`./build/vector-db.exe` and set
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
The process opens the file and builds the graph at most once. Blank lines
separate result sets.

```sh
printf '1,0,0\n2,0,0\n' | ./build/vector-db search "$db" 2 - --tag 7 --ef 32
```

Use `vector-db --help` for command syntax.

## Python adapter

The [adapter](../vector_db.py) uses the Python standard library. Run it from
the repository root. Reopen a file with a new `VectorDB(path)` instance.
Call `create(dimensions=...)` only when creating the file. Keep source
documents in your application and resolve the returned IDs to their text.
Use the same embedding model for the stored vectors and the queries.

For a file named `docs.vdb` that already contains three-dimensional vectors:

```python
from vector_db import VectorDB

db = VectorDB("docs.vdb")
hits = db.search_many([[1, 0, 0], [2, 0, 0]], k=2, tag=7, ef=64)
print([[hit.id for hit in query] for query in hits])
```

For a different executable, pass `binary=` or set `VECTOR_DB_BIN`.
Use `search_many` when several queries share a tag and search settings.
Each `add`, `info`, and `search` call starts its own process. See the
[local RAG tutorial](local-rag.md) for real embeddings and passages.
