# Vector DB documentation

Use Vector DB to search UTF-8 documents or precomputed vectors on the local filesystem. The CLI and embedded SDKs share the vector engine.

## Get started

- **Choose an installation.** Check [versions, supported systems and verified downloads](package-delivery.md).
- **Search documents in an app.** Follow the [Python](quickstart.md#python), [Node.js and TypeScript](quickstart.md#nodejs-and-typescript), or [Java](quickstart.md#java) example.
- **Search files from a terminal.** Try the [CLI](quickstart.md#cli) with the bundled examples.
- **Bring your own embeddings.** [Create a vector store](sdk.md#create-and-query-a-database-in-python) and query it by vector.
- **Install offline.** [Download the archives](quickstart.md#download-vector-db) for Windows, macOS, or Linux.
- **Using 0.1.4?** Follow the [versioned installation and offline examples](quickstart-0.1.4.md).

## Choose a storage format

| File | Use it for | Query path |
| --- | --- | --- |
| `.vdbcol` | Editable text and embeddings with tag filters and compaction. Share the collection between Python, Node.js, and Java. | Exact passage search with embedded Blink-8M. |
| `.vdbdoc` | A CLI snapshot of UTF-8 source files, passage offsets, and vectors. Rebuild the snapshot when the source changes. | Exact passage search using the embedding model that built it. |
| `.vdb` | An append-only store for fixed-dimensional float32 vectors, IDs, and integer tags. Keep application text in your own storage. | Exact search or HNSW. The CLI can select a route using a calibrated policy. |

## Guides

- [Search text files](native-text-search.md) and reopen a saved index.
- [Edit and compact document collections](sdk.md#editable-offline-document-collections) across Python, Node.js, and Java.
- [Search with your own vectors](usage.md#command-line) and reuse an [HNSW read session](usage.md#repeated-queries-in-a-read-session).
- [Retrieve passages and generate answers](local-rag.md) with the local RAG example.

## API reference

| Interface | Reference |
| --- | --- |
| CLI | Run `vector-db --help` for command syntax. See [vector commands](usage.md#command-line) and [text commands](native-text-search.md). |
| Python SDK | [Methods and examples](../bindings/python/README.md#api-reference) · [`vector_db` signatures](../bindings/python/vector_db/__init__.py) |
| Python CLI adapter | [`bindings.python.vector_db_cli` checkout examples](usage.md#python-adapter) |
| Java | [Methods and examples](../bindings/java/README.md#api-reference) |
| Node.js and TypeScript | [Methods and examples](../bindings/node/README.md#api-reference) · [Type declarations](../bindings/node/index.d.ts) |
| C | [Public header](../include/vector_db.h) |

## Development and benchmarks

- [v0.1.11 search and refresh measurements](../results/v0.1.11/linux-x64-live/README.md), [mixed search results](../results/v0.1.11/linux-x64-sdk/README.md) and [verification steps](refresh-validation.md)
- [v0.1.10 incremental refresh measurements](../results/v0.1.10/linux-x64-live/README.md) and [verification steps](https://github.com/andrei-tara/vector-db/blob/v0.1.10/docs/refresh-validation.md)

- [v0.1.9 live refresh results](../results/v0.1.9/linux-x64-live/README.md) and [reproduction steps](live-validation.md)
- [v0.1.9 development baseline](../results/v0.1.9/linux-x64-mixed/README.md) and [mixed benchmark replay](mixed-validation.md)
- [Current v0.1.11 changes and upgrade notes](v0.1.11.md)
- [v0.1.10 changes and upgrade notes](v0.1.10.md)
- [v0.1.9 changes and upgrade notes](v0.1.9.md)
- [v0.1.8 changes and release checklist](v0.1.8.md)
- [v0.1.7 changes and release checklist](v0.1.7.md)
- [Archived v0.1.5 development plan](v0.1.5-plan.md)
- [Build and test from source](usage.md#build-and-test) or [build SDK archives](sdk.md#build-release-archives).
- [Engine design](architecture.md) covers durability, recovery, and the query planner.
- [Benchmarks](benchmarks.md) links to recorded recall and latency measurements and reproduction commands.
- [Model provenance and license](../models/README.md) describes the shipped Blink-8M checkpoint.
