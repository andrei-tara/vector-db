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
