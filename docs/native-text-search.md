# Native text search

Build the C17 CLI with `-DBUILD_TESTING=OFF` to use it without Python. Download
the pinned static retrieval weights and the matching WordPiece vocabulary once.
The CLI loads both files from the model directory and runs offline thereafter.
[Build instructions](usage.md#build-and-test) · [Static retrieval model](https://huggingface.co/sentence-transformers/static-retrieval-mrl-en-v1)

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
cmake --build build --config Release

mkdir -p build/static-model
curl -fL 'https://huggingface.co/sentence-transformers/static-retrieval-mrl-en-v1/resolve/f60985c706f192d45d218078e49e5a8b6f15283a/0_StaticEmbedding/model.safetensors?download=true' \
  -o build/static-model/model.safetensors
curl -fL 'https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/d83dd3760b5bfe921f2fe125446b17bf0b7eda8c/vocab.txt' \
  -o build/static-model/vocab.txt
```

The static tokenizer uses the same vocabulary in the same ID order as the pinned
MiniLM vocabulary file above. The model loader reads the first 256 trained
coordinates of each weight row. It accepts the pinned model's single-tensor
SafeTensors layout.

## Search documents

```sh
./build/vector-db search-docs build/static-model 2 128 \
  'What happens if a write is interrupted before a complete record is written?' \
  docs/architecture.md docs/usage.md docs/local-rag.md
```

The command chunks the UTF-8 files at WordPiece token boundaries, embeds each
passage and the query, and runs exact squared L2 search in memory. It emits the
best passage per document, ordered by distance. The source path and zero-based
byte range `[start, end)` identify the passage in the original file. On Windows
use `./build/vector-db.exe` and pass the same arguments on one line.

Chunk sizes are between 1 and 254 WordPiece tokens. The chunker keeps a word
together when it fits in a fresh chunk. Chunks use no overlap. The tokenizer
validates UTF-8, folds ASCII case, and recognizes Unicode whitespace and common
punctuation. Non-ASCII case and accent normalization can differ from the
reference tokenizer. Queries over 254 tokens are rejected with an error.

`search-docs` builds a temporary in-memory index for each invocation. To store
individual embeddings in an existing 256-dimensional index, use `embed` to
produce a CSV vector for the native `add` and `search` commands. Use the same
model for the stored vectors and queries. [Vector CLI usage](usage.md#command-line)

```sh
./build/vector-db embed build/static-model 'How are incomplete records recovered?'
```

## Reopen a document index

Build a `.vdbdoc` file once, then reopen it with the same model and vocabulary.
The file contains the document text, source paths, passage offsets, and
embeddings. It preserves the indexed text even if you move or edit the
original files. Create an index at a new path to pick up document changes.

```sh
./build/vector-db index-docs build/manual.vdbdoc build/static-model 128 \
  docs/architecture.md docs/usage.md docs/local-rag.md
./build/vector-db search-doc-index build/manual.vdbdoc build/static-model 2 \
  'How are incomplete records recovered?'
```

Pass `-` as the query to keep the index and model open. Send one query per line.
The CLI embeds each query and emits an exact-ranked result table followed by a
blank line.

```sh
printf '%s\n' 'How are incomplete records recovered?' 'When does the planner choose exact search?' |
  ./build/vector-db search-doc-index build/manual.vdbdoc build/static-model 2 -
```

### Repeated search on SciFact

On an Apple M4, building the 23.7 MiB snapshot took 0.49 s. The corpus
contained 5,183 title-and-abstract documents and 16,205 passages at 128
WordPiece tokens per chunk.
All three modes returned identical output for 50 top-10 queries, including
the ranked sources, distances, byte offsets, and passage text.

| Search mode | Queries timed | p50 | p95 |
| --- | ---: | ---: | ---: |
| `search-docs`, rebuild per query | 50 | 230.52 ms | 379.42 ms |
| `search-doc-index`, reopen per query | 50 | 29.74 ms | 38.36 ms |
| `search-doc-index -`, reuse open index | 49 | 1.03 ms | 2.61 ms |

One-shot timings include process launch and output. The first batch response
took 36.18 ms, including startup. The batch row times the remaining 49 queries
from the request through the blank line after its result table. The one-shot
tests alternated which mode ran first for each query.

To reproduce the workload, prepare the [SciFact fixture](#reproduce), write
each document’s text to `corpus/<document-id>.txt`, then select labeled queries
in fixture order, starting with the first and taking every sixth. Build the
snapshot over `corpus/*.txt` with a chunk size of 128. Set `K` to 10 for both
one-shot commands and send the same query lines to the batch command.

### Compare with LanceDB on SciFact

The Apple M4 benchmark reopened the same 5,183 documents and 16,205 passages
in Vector DB and LanceDB 0.42.1. Both used the same 256-dimensional float32
vectors and the same native C query encoder. They returned the same ten ranked
documents, passage texts, and byte ranges for all 300 labeled queries.
Both achieved **0.5921 nDCG@10, 71.28% document recall@10, and 0.5613 MRR@10**.
The largest squared L2 distance difference was `2.80e-7`.

| Operation | Vector DB p50 / p95 | LanceDB p50 / p95 |
| --- | ---: | ---: |
| Reopen store, model already loaded | 6.72 / 8.77 ms | 0.98 / 2.03 ms |
| Reopen store through first result, model already loaded | 7.32 / 10.13 ms | 6.49 / 13.62 ms |
| Load model and reopen store through first result | 24.73 / 34.64 ms | 24.15 / 54.25 ms |
| Warm text query | **0.67 / 1.31 ms** | 4.92 / 7.62 ms |

Vector DB loads and checksums the snapshot at open. LanceDB opens the table
handle and reads passage data during search. With the stores and models open,
LanceDB took 7.3× as long at the median and 5.8× as long at p95. With LanceDB's
default thread settings, its warm latency was 4.72 / 6.54 ms against Vector DB's
0.68 / 1.35 ms. A second single-worker run from a regenerated snapshot measured
0.76 / 3.15 ms for Vector DB and 5.83 / 12.74 ms for LanceDB.
[Recorded results](../results/scifact-document-reopen.json)

The benchmark uses a warm filesystem cache, preloaded libraries, 30 paired
reopens, and 900 warm queries per engine. The main run sets Lance's compute
and I/O pools to one worker each. For each query, both engines perform exact
squared L2 search, keep the best passage per document, and materialize the
passage text and offsets. LanceDB searches through its Python and Arrow API.
It requests the top 109 passages in one scan, a corpus-specific bound that
guarantees ten distinct documents. Vector DB calls its C document search via
`ctypes`. The harness copies the LanceDB vectors directly from the checked C
snapshot and verifies that they survive persistence bit for bit.
[LanceDB exact scan API](https://lancedb.github.io/lancedb/python/python/) · [Lance threading](https://lance.org/guide/performance/)

#### Reproduce the LanceDB comparison

Prepare the pinned model and the [SciFact fixture](#reproduce). From the
repository root on macOS or Linux, run the following with `uv`.

```sh
make all benchmark-doc-lib
root=$PWD
fixture=$root/build/scifact/scifact
work=$(mktemp -d "$root/build/scifact-reopen.XXXXXX")
mkdir "$work/corpus"
awk -F '\t' -v corpus="$work/corpus" '{ path = corpus "/" $1 ".txt"; print $2 > path; close(path) }' \
  "$fixture/documents.tsv"
(cd "$work" && "$root/build/vector-db" index-docs scifact.vdbdoc "$root/build/static-model" 128 corpus/*.txt)
uv run --script tools/measure_document_reopen.py build/libvdb-doc-benchmark.so \
  "$work/scifact.vdbdoc" build/static-model "$fixture/queries.tsv" "$fixture/qrels/test.tsv" \
  "$work/lance" > "$work/timings.json"
```

Use `--lance-threads default` and a fresh LanceDB directory for the run with
LanceDB's default thread settings.

## SciFact chunk-size comparison

The C benchmark used 5,183 title-and-abstract documents and all 300 labeled
test queries. It used the same model, exact search, and non-overlapping chunking
throughout. Each document ranked by its closest passage and appeared at most
once in the top ten. Relevance scores use SciFact's document-level judgments.
[BEIR SciFact dataset](https://github.com/beir-cellar/beir#datasets)

| WordPiece tokens per chunk | Passages indexed | nDCG@10 | Document recall@10 | MRR@10 |
| ---: | ---: | ---: | ---: | ---: |
| 32 | 57,293 | 0.58030 | 0.71833 | 0.54248 |
| 64 | 29,829 | 0.58003 | **0.74689** | 0.53313 |
| 128 | 16,205 | **0.59213** | 0.71278 | **0.56130** |
| 254 | 9,403 | 0.56902 | 0.70178 | 0.53479 |

On this corpus, 64-token chunks returned more relevant documents in the top
ten. The 128-token chunks ranked relevant documents earlier and indexed about
46% fewer passages. Document-level judgments establish whether the right
abstract was found. They cannot establish whether the returned passage
contains enough evidence to answer a question.

### Reproduce

`jq` and `unzip` prepare the public fixture. The benchmark itself runs in C.

```sh
mkdir -p build/scifact
curl -fL 'https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip' \
  -o build/scifact/scifact.zip
unzip -oq build/scifact/scifact.zip -d build/scifact
fixture=build/scifact/scifact
jq -r '[._id, ((.title + " " + .text) | gsub("[\r\n\t]"; " "))] | join("\t")' \
  "$fixture/corpus.jsonl" > "$fixture/documents.tsv"
jq -r '[._id, (.text | gsub("[\r\n\t]"; " "))] | join("\t")' \
  "$fixture/queries.jsonl" > "$fixture/queries.tsv"
./build/vector-db bench-chunks build/static-model "$fixture/documents.tsv" \
  "$fixture/queries.tsv" "$fixture/qrels/test.tsv" 32 64 128 254
```
