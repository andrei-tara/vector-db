# Native text search

Use the CLI to search UTF-8 files offline and return passages with source paths and byte ranges. The [release CLI](quickstart.md#cli) includes Blink-8M. For a default [source build](usage.md#build-and-test), pass the checked-in `models/blink-8m.vdbmodel` file where examples use `--builtin`. [Model provenance and license](../models/README.md)

| Command | Use it to |
| --- | --- |
| `search-docs` | Chunk and search source files in one invocation. |
| `index-docs` | Save source text, passage offsets, and embeddings to a `.vdbdoc` snapshot. |
| `search-doc-index` | Search a snapshot with the same model, one query or a batch at a time. |
| `embed` | Output a 256-dimensional CSV vector from text with Blink-8M. |
| `pack-model` | Package supported model weights and vocabulary in one file. |
| `bench-chunks` | Compare retrieval quality across chunk sizes on labeled questions. |

For applications that update or delete documents, use an [editable SDK collection](sdk.md#editable-offline-document-collections).

## Search documents

```sh
./build/vector-db search-docs models/blink-8m.vdbmodel 2 128 \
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
validates UTF-8. The original static model folds ASCII case and recognizes
Unicode whitespace and common punctuation. Its non-ASCII case and accent
normalization can differ from the reference tokenizer, and its queries are
limited to 254 tokens. Blink uses the normalization and query limit above.

`search-docs` builds a temporary in-memory index for each invocation. To store
individual embeddings in an existing 256-dimensional index, use `embed` to
produce a CSV vector for the native `add` and `search` commands. Use the same
model for the stored vectors and queries. [Vector CLI usage](usage.md#command-line)

```sh
./build/vector-db embed models/blink-8m.vdbmodel 'How are incomplete records recovered?'
```

## Reopen a document index

Build a `.vdbdoc` file once, then reopen it with the same model and vocabulary.
The file contains the document text, source paths, passage offsets, and
embeddings. It preserves the indexed text even if you move or edit the
original files. Create an index at a new path to pick up document changes.

New snapshots validate their metadata at reopen, load and validate the full
vector section on the first exact query, and read source text only for documents
that appear in the results. The open process caches vectors and the text it has
retrieved. Existing version 1 snapshots still open through the original reader.
Rebuild at a new path to use metadata-first reopening.

```sh
./build/vector-db index-docs build/manual.vdbdoc models/blink-8m.vdbmodel 128 \
  docs/architecture.md docs/usage.md docs/local-rag.md
./build/vector-db search-doc-index build/manual.vdbdoc models/blink-8m.vdbmodel 2 \
  'How are incomplete records recovered?'
```

Pass `-` as the query to keep the index and model open. Send one query per line.
The CLI embeds each query and emits an exact-ranked result table followed by a
blank line.

```sh
printf '%s\n' 'How are incomplete records recovered?' 'When does the planner choose exact search?' |
  ./build/vector-db search-doc-index build/manual.vdbdoc models/blink-8m.vdbmodel 2 -
```

## Build with embedded Blink-8M

The CMake build can include the checked-in Blink-8M weights and tokenizer
inside the Windows, Linux, or macOS executable. CMake checks the model's
SHA-256 before linking. The build uses only local project files.

```sh
cmake -S . -B build-blink -DCMAKE_BUILD_TYPE=Release -DVDB_BUILTIN_BLINK=ON
cmake --build build-blink --config Release
```

Copy the executable to the destination machine. Use `--builtin` in the model
position. The CLI reads the model directly from the executable at runtime.
You can still pass a model file or asset directory to use different weights.

```sh
./build-blink/vector-db search-docs --builtin 2 128 "How are incomplete records recovered?" docs/architecture.md docs/usage.md
./build-blink/vector-db index-docs manual.vdbdoc --builtin 128 docs/architecture.md docs/usage.md
./build-blink/vector-db search-doc-index manual.vdbdoc --builtin 2 "When does the planner choose exact search?"
```

On Windows run `build-blink\vector-db.exe` from Command Prompt. The embedded
model uses the same fingerprint as the standalone packed Blink-8M file, so
document indexes can be reopened with either. The embedded weights add about
29.5 MiB to the executable.

## Document snapshot benchmarks

### Repeated search on SciFact

In the original snapshot benchmark on an Apple M4, building the 23.7 MiB
snapshot took 0.49 s. The corpus contained 5,183 title-and-abstract documents
and 16,205 passages at 128 WordPiece tokens per chunk.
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
snapshot over `corpus/*.txt` with the [static retrieval model](#static-retrieval-model-for-benchmarks)
and a chunk size of 128. Set `K` to 10 for both one-shot commands and send the
same query lines to the batch command.

### Compare with LanceDB on SciFact

On an Apple M4 with a warm filesystem cache, all three paths searched the
same 5,183 documents and 16,205 SciFact passages with one native C query
encoder and identical 256-dimensional float32 embeddings. All 300 labeled
queries returned identical ranked sources, passage text, and byte ranges.
All paths scored **0.5921 nDCG@10, 71.28% document recall@10, and 0.5613 MRR@10**.

| Operation | Vector DB metadata-first p50 / p95 | Vector DB original p50 / p95 | LanceDB 0.42.1 p50 / p95 |
| --- | ---: | ---: | ---: |
| Reopen store with model loaded | **0.23 / 0.83 ms** | 6.59 / 9.92 ms | 1.25 / 2.38 ms |
| Reopen store through first result with model loaded | **5.35 / 8.15 ms** | 7.35 / 11.83 ms | 8.14 / 12.57 ms |
| Load model, reopen, and return first result | **22.83 / 30.58 ms** | 24.41 / 35.43 ms | 26.24 / 34.23 ms |
| Warm text query | 0.72 / 2.32 ms | 0.70 / 2.36 ms | 5.19 / 13.30 ms |

The harness measures 30 paired reopens and 900 warm queries per engine with
preloaded libraries. It uses exact squared L2 search and one worker in each of
Lance's compute and I/O pools. LanceDB uses its Python and Arrow API and requests
the exact top 109 passages in one scan, which guarantees ten distinct
documents for this corpus. Vector DB calls the C document search via
`ctypes`. All paths materialize the winning passage text and offsets.
In a separate run with LanceDB's default thread settings, warm p50 was 6.03 ms
for LanceDB and 0.89 ms for metadata-first Vector DB.
[Metadata-first results](../results/scifact-document-lazy-reopen.json) · [Original comparison](../results/scifact-document-reopen.json) · [LanceDB exact scan API](https://lancedb.github.io/lancedb/python/python/)

#### Single-pass document ranking

The C search walks passages in document order. It ranks each document by its
closest passage and keeps one winner per document. The previous search could
repeat the vector scan with a larger candidate list when multiple hits came
from the same document.

| Warm text query | p50 | p95 |
| --- | ---: | ---: |
| Vector DB single pass | **0.385 ms** | **0.834 ms** |
| Vector DB at `05c726a` | 0.651 ms | 1.134 ms |
| LanceDB 0.42.1 exact | 4.577 ms | 8.084 ms |

The three paths used the same SciFact embeddings and 300 queries. Each engine
ran 900 timed warm queries, including query embedding and passage retrieval.
They returned the same ranked sources, passages, and byte ranges for every
query. Vector DB distances matched exactly before and after. LanceDB's largest
squared L2 distance difference was `2.80e-7`. A repeat measured 0.387 / 0.901 ms
for single pass, 0.661 / 1.284 ms for the previous build, and 4.850 / 7.416 ms
for LanceDB.
[Recorded results](../results/scifact-document-single-pass.json)

#### Reuse the CLI process

A caller can keep `search-doc-index INDEX MODEL_DIR K -` running as a local
worker. Send one line over stdin for each query and read through the blank line
after each result table. The process keeps the model and the open index across
requests. Close its stdin to shut it down.

Using the same 300 questions, a fresh CLI process took **30.68 ms p50 /
38.49 ms p95** over 30 queries. The resident process returned its first
result in **30.99 ms**, then took **0.61 ms p50 / 1.17 ms p95** over the other
299 queries. The measurements include command output and process launch where
applicable. The fresh and resident processes returned identical output on
all 30 paired queries.

#### Reproduce the LanceDB comparison

Prepare the pinned model and the [SciFact fixture](#reproduce). The commands
below build the current reader and the original CLI used to write a version 1
snapshot. Run them from the repository root on macOS or Linux with `uv`.

```sh
make all benchmark-doc-lib
root=$PWD
fixture=$root/build/scifact/scifact
work=$(mktemp -d "$root/build/scifact-reopen.XXXXXX")
mkdir "$work/corpus" "$work/eager-source"
git archive 4443e3a | tar -x -C "$work/eager-source"
make -C "$work/eager-source"
awk -F '\t' -v corpus="$work/corpus" '{ path = corpus "/" $1 ".txt"; print $2 > path; close(path) }' \
  "$fixture/documents.tsv"
(
  cd "$work" &&
  "$root/build/vector-db" index-docs scifact.vdbdoc "$root/build/static-model" 128 corpus/*.txt &&
  "$work/eager-source/build/vector-db" index-docs eager.vdbdoc "$root/build/static-model" 128 corpus/*.txt
)
uv run --script tools/measure_document_reopen.py build/libvdb-doc-benchmark.so \
  "$work/scifact.vdbdoc" build/static-model "$fixture/queries.tsv" "$fixture/qrels/test.tsv" \
  "$work/lance" --eager-snapshot "$work/eager.vdbdoc" --cli build/vector-db > "$work/timings.json"
```

Use `--lance-threads default` and a fresh LanceDB directory to measure LanceDB
with its default thread settings.

To compare the single-pass ranker with the previous build, use the same version 2
snapshot with both libraries. Run this from the repository root after preparing
`$work/scifact.vdbdoc` above.

```sh
mkdir "$work/search-baseline"
git archive 05c726a | tar -x -C "$work/search-baseline"
make -C "$work/search-baseline" benchmark-doc-lib
uv run --script tools/measure_document_reopen.py build/libvdb-doc-benchmark.so \
  "$work/scifact.vdbdoc" build/static-model "$fixture/queries.tsv" "$fixture/qrels/test.tsv" \
  "$work/lance-single-pass" --baseline-library "$work/search-baseline/build/libvdb-doc-benchmark.so" \
  > "$work/single-pass-timings.json"
```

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

## Static retrieval model for benchmarks

The historical static-retrieval and LanceDB benchmarks use a separate
Sentence Transformers checkpoint. Fetch those assets to reproduce the
recorded measurements. [Sentence Transformers checkpoint](https://huggingface.co/sentence-transformers/static-retrieval-mrl-en-v1)

```sh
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

## Pack the embedding model

Run `pack-model` once to save the vocabulary and the 256 float32 coordinates
used by Vector DB in one `.vdbmodel` file. Use that file anywhere a model
directory is accepted. The CLI validates the packed weights and vocabulary
at load and keeps the same model fingerprint, so existing document indexes
can use the packed model directly.

```sh
./build/vector-db pack-model build/static-model build/static.vdbmodel
./build/vector-db embed build/static.vdbmodel 'How are incomplete records recovered?'
```

### Startup on SciFact

Packing reduced the model assets from 119.4 MiB to 30.0 MiB. The benchmark
used the same saved index for 5,183 SciFact documents and 16,205 passages.
All 300 labeled queries produced bit-identical float32 embeddings and
identical ranked results. The two models also produced byte-identical
snapshots when rebuilding the full corpus.

| Operation | Original p50 / p95 | Packed p50 / p95 |
| --- | ---: | ---: |
| Load model | 15.78 / 18.27 ms | **10.06 / 11.84 ms** |
| Load model and obtain its index fingerprint | 19.34 / 21.78 ms | **10.07 / 11.85 ms** |
| Fresh CLI through first result | 27.09 / 29.40 ms | **18.06 / 19.89 ms** |

The benchmark ran 60 paired trials on an Apple M4 with a warm filesystem
cache. First-query timings include process launch, query embedding, index
reopen, and the complete result output. A repeat measured 27.69 / 30.05 ms
with the original model and 18.19 / 20.32 ms with the packed file.
[Recorded results](../results/scifact-packed-model.json)

To reproduce, set `work` and `fixture` and prepare `scifact.vdbdoc` using
the corpus setup in [Reproduce the LanceDB comparison](#reproduce-the-lancedb-comparison).
Run these commands from the repository root after building the CLI and
`benchmark-doc-lib`.

```sh
./build/vector-db pack-model build/static-model "$work/static.vdbmodel"
python3 tools/measure_packed_model.py build/vector-db build/libvdb-doc-benchmark.so \
  "$work/scifact.vdbdoc" build/static-model "$work/static.vdbmodel" \
  "$fixture/queries.tsv" "$fixture/qrels/test.tsv"
```

### Vector DB vs. Blink-8M on SciFact

**Vector DB** uses our native C encoder and packed model format with Sentence
Transformers' `static-retrieval-mrl-en-v1` weights truncated to 256 dimensions.
The Blink-8M entry uses Minish's 256-dimensional model through Model2Vec's
Rust backend. [Sentence Transformers checkpoint](https://huggingface.co/sentence-transformers/static-retrieval-mrl-en-v1/tree/f60985c706f192d45d218078e49e5a8b6f15283a)

Both models embedded the same 16,205 passages from 5,183 SciFact documents
and the same 300 labeled questions. Both used 256-dimensional, L2-normalized
FP32 vectors and Vector DB's single-pass exact ranker. The benchmark reuses
the same source text, passage boundaries, and document IDs for both indexes.

| Metric | Vector DB | Blink-8M |
| --- | ---: | ---: |
| nDCG@10 | 0.5921 | **0.6462** |
| Document recall@10 | 71.28% | **78.38%** |
| MRR@10 | 0.5613 | **0.6130** |
| Model assets | 31,486,076 bytes | 31,438,792 bytes |

Blink improved nDCG@10 by 5.41 points on the 0–100 scale. The paired query
bootstrap yielded a 95% interval from 2.11 to 8.68 points. Blink scored
higher on 78 questions, Vector DB scored higher on 39, and they tied
on 183. [Recorded results](../results/scifact-blink-model-comparison.json)

| Latency | Vector DB p50 / p95 | Blink-8M p50 / p95 |
| --- | ---: | ---: |
| Open model | **8.02 / 11.40 ms** | 14.36 / 24.63 ms |
| Open model and index through first result | **12.90 / 18.18 ms** | 19.59 / 33.05 ms |
| Warm query encoding | 8.29 / 15.58 µs | 7.88 / 21.92 µs |
| Warm text query | 0.317 / 0.503 ms | 0.319 / 0.480 ms |

The Apple M4 run used a warm filesystem cache, preloaded libraries, and one
worker per model. It measured 30 paired starts and 900 warm queries per
model. The Python harness calls the Vector DB C API and the
official `model2vec-rs` 0.6.1 Python binding for Blink. First-result and warm
query timings include query encoding, exact ranking, and passage
materialization. The startup rows exclude process launch and library imports.
A repeat reproduced the quality scores and measured 0.307 ms and 0.311 ms
warm p50 for Vector DB and Blink respectively. An exhaustive float64
scan confirmed Blink's rankings for all 300 questions.
[Blink-8M checkpoint](https://huggingface.co/minishlab/blink-8M/tree/ba7762055430a762ddaa820f27ce1595a8832783)

Download the [static retrieval model assets](#static-retrieval-model-for-benchmarks) and prepare the
[SciFact TSV fixture](#reproduce). From the repository root, build the shared
benchmark library, create the 128-token snapshot, and run the comparison
with `uv`.

```sh
make all benchmark-doc-lib
root=$PWD
fixture=$root/build/scifact/scifact
work=$(mktemp -d "$root/build/scifact-blink.XXXXXX")
mkdir "$work/corpus" "$work/blink-8m"
awk -F '\t' -v corpus="$work/corpus" '{ path = corpus "/" $1 ".txt"; print $2 > path; close(path) }' \
  "$fixture/documents.tsv"
./build/vector-db pack-model build/static-model "$work/static.vdbmodel"
(cd "$work" && "$root/build/vector-db" index-docs scifact.vdbdoc static.vdbmodel 128 corpus/*.txt)

blink_rev=ba7762055430a762ddaa820f27ce1595a8832783
for asset in config.json tokenizer.json model.safetensors; do
  curl -fL "https://huggingface.co/minishlab/blink-8M/resolve/$blink_rev/$asset" \
    -o "$work/blink-8m/$asset"
done
RAYON_NUM_THREADS=1 uv run --python 3.12 --script tools/measure_blink_scifact.py \
  build/libvdb-doc-benchmark.so "$work/scifact.vdbdoc" "$work/static.vdbmodel" \
  "$work/blink-8m" "$work/blink.vdbdoc" "$fixture/queries.tsv" "$fixture/qrels/test.tsv" \
  > "$work/blink-comparison.json"
```

### Run Blink-8M natively in C

Pass the checked-in `models/blink-8m.vdbmodel` to use the pinned checkpoint.
The CLI also accepts the original model asset directory. Native Blink handles
WordPiece and BERT normalization in C, skips unknown tokens during pooling,
and follows the checkpoint's 8,192-token query limit. The Unicode tables
are compiled into the executable. Use the same weights for document and
query embeddings.

```sh
./build/vector-db index-docs build/blink-manual.vdbdoc models/blink-8m.vdbmodel 128 \
  docs/architecture.md docs/usage.md docs/local-rag.md
./build/vector-db search-doc-index build/blink-manual.vdbdoc models/blink-8m.vdbmodel 2 \
  'How are incomplete records recovered?'
```

The native and Rust implementations generated bit-identical embeddings for
all 16,205 SciFact passages and 300 queries. Their ranked passages, byte
offsets, and squared L2 distances matched for every query. Both scored
0.6462 nDCG@10, 78.38% recall@10, and 0.6130 MRR@10.
[Recorded results](../results/scifact-native-blink.json)

The native Windows job checks the checked-in model file and the embedded
model against a fixture generated by Model2Vec Rust 0.6.1. The fixture covers
embeddings, ranked passages, distances, and byte ranges.

| Latency | Native C Blink p50 / p95 | Rust Blink p50 / p95 |
| --- | ---: | ---: |
| Open model | **8.38 / 10.58 ms** | 15.96 / 27.62 ms |
| Open model and index through first result | **13.79 / 16.90 ms** | 21.47 / 36.65 ms |
| Warm query encoding | **10.29 / 25.96 µs** | 21.54 / 53.88 µs |
| Warm text query | 0.424 / 1.325 ms | 0.449 / 1.362 ms |

Both paths used the same C ranker on an Apple M4 with preloaded libraries,
one worker, and a warm filesystem cache. The native packed Blink file measured
29.5 MiB. A repeat measured 7.97 ms versus 15.70 ms at model-open p50 and
0.398 ms versus 0.409 ms at warm-query p50 for C and Rust respectively.

To repeat the three-way comparison on the same passages, use the model and
snapshot paths prepared above. The benchmark writes separate Rust and native
Blink snapshots and checks every embedding and ranked result.

```sh
RAYON_NUM_THREADS=1 uv run --python 3.12 --script tools/measure_blink_scifact.py \
  build/libvdb-doc-benchmark.so "$work/scifact.vdbdoc" "$work/static.vdbmodel" \
  "$work/blink-8m" "$work/blink-rust-compare.vdbdoc" "$fixture/queries.tsv" "$fixture/qrels/test.tsv" \
  --native-blink-model models/blink-8m.vdbmodel \
  --native-blink-snapshot "$work/blink-c-compare.vdbdoc" > "$work/native-blink-comparison.json"
```
