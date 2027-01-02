# Engine design

## Scope

The `.vdb` vector store holds vectors, unsigned 64-bit IDs, and one unsigned 32-bit tag
per vector. Dimensions are fixed when the file is created. The store is
insert-only and designed for a local filesystem. Search loads vectors into
memory. HNSW can be loaded from a sidecar on reopen and reused across a batch
or an open [read session](usage.md#repeated-queries-in-a-read-session).
Application text and metadata live outside this store. [Editable document collections](sdk.md#editable-offline-document-collections) and [CLI snapshots](native-text-search.md#reopen-a-document-index) use their own file formats.

## Storage and recovery

A versioned header records the dimension. Each fixed-size frame stores an
ID, a tag, the little-endian float32 vector, and a checksum. Writers take an
exclusive file lock and sync once per individual append or explicit batch. Linux and macOS use POSIX
locks and Windows uses a Win32 byte-range lock.

Each SDK writer builds an in-memory hash table of IDs on its first append.
It checks all complete frames without retaining their vectors. Each subsequent
append locks the file and checks its identity, length, modification and change
times. A mismatch or unavailable metadata forces validation from disk.
On POSIX, the first external change triggers a full validation and starts
a rolling fingerprint. Subsequent appends from another writer can reuse
the ID table after verifying the previous bytes and validating the new frames.
Windows can give rapid same-size edits identical timestamps. The SDK
writer checkpoints the file change journal under lock. With matching metadata
and a positive matching update sequence number, it can reuse the table. When
the journal check fails or is unavailable, it fingerprints the entire prefix.
A fingerprint mismatch forces a fresh load with per-frame checksum validation.

For a batch, the writer stages IDs and checksummed frames under the lock,
then writes them together. Only a successful sync commits the staged IDs.
Validation failure removes the staged entries in reverse insertion order.
POSIX vector operations use a process-local guard keyed by device and inode
so hard links share a lock while unrelated stores can progress independently.
Windows uses kernel range locks and a mutex on each writer handle.
An I/O failure discards the table. Idle writers keep no open file or lock.
This optimization assumes a local filesystem with reliable metadata and
cooperating writers. On Linux and macOS, a warm append does not recheck
unchanged historical frames for silent corruption.

Readers accept the complete prefix of a short final frame. The next append
truncates the incomplete tail before writing. An invalid checksum in a full
frame causes the read to fail. If syncing an append fails, reopen the file and
check whether the ID exists before retrying. Tests cover concurrent writers,
partial-tail recovery, and, on POSIX, a writer interrupted mid-record.
[Store implementation](../src/store.c) · [CLI tests](../tests/test_cli.py)

## Shared snapshots and refresh

Direct vector searches and metadata lookups check the file identity, size,
modification time and change time under the database lock. Windows also
verifies the log fingerprint. The POSIX fast path assumes a local filesystem
with reliable change times. Silent changes that preserve all of these
attributes can escape a warm check. A cold metadata lookup validates the
header and complete frames without retaining vectors. The process caches
up to 16 recent metadata entries.

Readers with the same path, index mode and row layout can share a validated
snapshot. Each reader has its own result buffer, search breadth and HNSW
workspace. The last reader to close or switch snapshots releases the old
data. A read session pins its snapshot until a successful refresh. Each
direct search automatically checks for a newer generation. A batch checks
once and uses the same snapshot for all queries.

Refresh constructs a replacement before switching the reader. For bounded
HNSW growth, the engine holds the read lock while verifying the entire
old log and validating every complete new frame. On POSIX, validation of
at least 16 MiB saves the running hash state at a stripe boundary near
the midpoint. Subsequent incremental checks can read both ranges in
parallel from the same locked descriptor. The first range must reproduce
the saved state and the second must reproduce the old fingerprint before
the builder can reuse any rows. Windows keeps the serial path. A changed
prefix forces full frame validation under the same lock.

After closing the descriptor the builder releases the local database guard.
Each generation owns its graph. The first incremental refresh copies the
pinned rows into aligned storage with room for at most the remaining
growth allowance or the current row count, whichever is smaller. Later
builders can reserve unused space at the end. Each reader sees only its
own row count and its prefix remains immutable. If a build fails after reserving
space, that range stays unavailable for reuse. A stale builder or a builder that
runs out of space copies the prefix into a separate allocation.

The builder inserts new rows in log order. Earlier rows keep their physical
positions and the original graph entry point. Deterministic level sampling
continues at the old row count. Owned rows whose width is a multiple of
64 bytes have the same cache-line alignment as a mapped layout.
On Linux, the builder requests transparent huge pages for whole pages
inside private vector prefixes of at least 64 MiB. The kernel can ignore
this hint. The copy proceeds with ordinary pages when unavailable.

A refresh sees the generation captured by the locked read. An append
during graph construction can finish before refresh returns and belongs
to a later generation. The pool checks file identity and generation again
on the next lookup. Indexed misses use eight path-hashed locks to prevent
duplicate builds. Unrelated misses can share a lock. Writers and pinned
queries never take a builder lock.

Only derived cache writes are deferred. The cumulative allowance is the
base row count divided by 256, rounded down and clamped to 2,048–16,384
rows. The engine uses the last nondeferred generation as the base. A
larger change or a cold open uses the persistent cache path, which can
cost more after deferred updates. The live permutation is never written
as a canonical graph. Pinned readers can keep multiple graphs alive
during catch-up. Refresh still reads the entire old log. A failed refresh leaves the pinned data intact.
The writer syncs the vector log before reporting success.

## HNSW distance scoring

For 96- and 256-dimensional queries, GCC and Clang x86-64 builds select
AVX-512F or AVX2 with FMA at runtime when the CPU and OS support them.
ARM64 uses NEON. Other widths and unsupported processors keep the portable
path. No architecture-specific build flag is required.

For 96 dimensions, the AVX-512 scorer loads the query into six registers
once per neighborhood. It reuses those values across neighbors and keeps
the previous order of the two multiply-add chains and final reduction.
See the [SDK measurements](performance.md#sdk-search-on-50000-deep-vectors).

The vectorized paths use float32 estimates to order candidates whose
distance bounds are disjoint. Overlapping bounds and overflow trigger
the ordered double-precision calculation. The engine also recomputes
each returned distance in double precision. For graphs with 32-bit row
indices, a sorted shortlist handles search widths up to 1,536 for 96
dimensions and up to 64 for 256 dimensions. The first 256 slots fit in
a local buffer. For a wider shortlist the reader allocates one reusable
24 KiB buffer on first use. Searches beyond the shortlist limits use heaps.

The shortlist first estimates an upper bound on the insertion position.
Each probe compares the incoming upper distance bound with the stored
lower bound. A disjoint nearer hit can move left safely. An ambiguous
probe moves right, so the tentative position may be too far right.
If the preceding row is provably closer, the position is correct.
Otherwise a second search of the prefix resolves overlapping distances
in double precision, then breaks ties by ID and row. This preserves
the expansion order even if the float bounds overlap or overflow.

Each search workspace tracks which rows the current query has visited.
Up to 65,536 rows, it uses a byte per row and clears the marks after 255
generations. Larger graphs share one 64-bit word among 32 consecutive
rows. Its high 32 bits identify the generation. Each bit in the low half
marks one visited row. A search treats stale bits as zero on first access.
Only a 32-bit generation rollover requires clearing the full array.
At 1M rows the marks take 250,000 bytes per reader, down from 4,000,000.
These changes leave the on-disk graph and the search API unchanged.

## Persistent HNSW graph

The optional `FILE.hnsw` sidecar stores little-endian adjacency lists. Its
header identifies the cache format, construction parameters, dimensions,
record count, and an XXH64 fingerprint of the complete log prefix. Loading checks
that identity, the adjacency bounds, and a digest over the cache bytes. The
database log remains the source of vectors and tags.

A valid version 1 sidecar is verified against the log and rewritten as version
2 using the existing graph. Both versions open the same `.vdb` files.

Base and upper-layer adjacency arrays use unsigned 32-bit row positions for
graphs with up to 4,294,967,295 rows. Larger in-memory graphs use two words
per position. The engine resolves row positions to unsigned 64-bit application
IDs when scoring candidates. Existing sidecars supply the same 32-bit positions
to the compact graph on reopen.

When growth exceeds the incremental allowance on a native little-endian float host,
the engine reconstructs the old rows in insertion order while fingerprinting
the log. It checks the result against the prior snapshot before use. A mismatch
forces full frame validation under the same lock. New frames always undergo
checksum and value checks.

The optional `FILE.hnsw.layout` sidecar stores reordered vectors, IDs, tags,
and graph arrays together. On reopen, the reader checks the log length
under a read lock. It verifies the complete prefix against the recorded
XXH64 fingerprint while loading and validating the sidecar arrays. Both
checks must pass before the snapshot is returned. When a read-only map is
available, the snapshot uses vectors, tags, and links directly from the
existing sidecar. IDs and nodes are copied for alignment. The snapshot
owns the map for the lifetime of its readers.

Layout version 2 places the vector array immediately after a 128-byte
header. Rows whose size is a multiple of 128 bytes, including 96-dimensional
float32 vectors, stay aligned in a page-aligned mapping. An older layout
causes a cache miss. The next reordered open rebuilds the layout and saves
it when the directory is writable. The database log and the `FILE.hnsw`
graph format are unchanged. Alternating old and new clients on one file
can cause repeated cache rebuilds.

Treat a sidecar held by a live session as immutable. On a miss, the reader
can use `FILE.hnsw` as the source graph, reorder the snapshot, and publish
the new sidecar by atomic replacement. If mapping is unavailable, Vector DB
can load the same sidecar into owned buffers.

After an append the engine can extend a version 2 graph in log order. It
validates the old prefix and current snapshot fingerprints against the same
locked file, checks the graph digest and bounds links to the old row count.
Only new rows require HNSW insertion. Loading, validation, saving and optional
layout reordering still involve the full snapshot. The previous reader stays
usable until refresh succeeds. An incomplete tail leaves the identity of the
complete prefix intact. When publishing the new graph, the
engine writes a sibling temporary file and verifies the log prefix again under
a shared lock before replacing the cache. An append that advances the log during
the rebuild prevents publication of that older graph. A missing, incompatible, or
corrupt cache triggers a rebuild. Queries can still use an in-memory graph
when the sidecar cannot be opened or saved. [Cache implementation](../src/graph_cache.c)

## Search paths

| Path | Behavior |
| --- | --- |
| Exact | Computes squared L2 distance for eligible rows. Ties resolve by ID. |
| HNSW | Loads or builds a deterministic multilayer graph. Traversal visits rows of any tag and filters the retained candidates before returning hits. SDK readers can [opt into an exact fallback](sdk.md#search-with-selective-tags) if a tag filter yields too few hits. |
| Planner | Counts eligible rows, selects exact or HNSW from a calibrated policy, and falls back to exact if HNSW returns too few eligible hits. |

[Search implementation](../src/search.c) · [HNSW implementation](../src/hnsw.c) · [HNSW paper](https://arxiv.org/abs/1603.09320)

## Query planner

A policy records the corpus size, vector dimension, requested `k`, recall
target, and an HNSW breadth for each eligibility bucket. Given a matching
corpus shape, the planner chooses the closest calibrated percentage at or
below the eligible share. It uses exact search below 1% eligibility, when the
shape or requested `k` differs, or when fewer than `k` rows are eligible.

Calibration measures mean recall over example queries. Returning the required
number of hits can still miss closer neighbors. Use representative vectors,
filters, and questions when calibrating a policy. The observed switch at 35%
was specific to [the recorded GloVe workload](benchmarks.md#filter-aware-query-planner).

[Planner source](../src/planner.c) · [CLI usage](usage.md#command-line)
