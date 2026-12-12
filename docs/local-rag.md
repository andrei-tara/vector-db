# Local RAG over documentation

Build the database using the [build instructions](usage.md#build-and-test),
then install [uv](https://docs.astral.sh/uv/getting-started/installation/).
Run from the repository root:

```sh
uv run --no-project --python 3.12 --with "sentence-transformers==5.1.2" --with "transformers==4.57.1" --with "torch==2.9.1" python -m examples.local_rag --download
```

The first run downloads about 4 GB of model weights and the Python 3.11.9
documentation for `sqlite3`, `subprocess`, and `pathlib`. The corpus also
includes this repository’s README and planner benchmark. After setup, omit
`--download` and use uv’s `--offline` flag. Add `--retrieval-only` to skip
loading and running the answer model. Pass quoted questions as positional
arguments to query the same corpus.

## How retrieval works

1. MPNet embeds documentation passages and questions. Vector DB stores the passages’ embeddings and returns 32 nearest IDs per question.
2. A MiniLM cross-encoder reranks those passages. The script selects a paragraph from the highest-ranked passage as answer context.
3. Qwen2.5 1.5B Instruct answers using that context. The script prints raw database ranks, the two highest-ranked passages with source line references, the paragraph sent to the model, and the answer.

For example, “How can Path.mkdir create missing parent directories?” should
retrieve the `Path.mkdir` section and answer `parents=True`. Inspect the
printed paragraph to verify the answer against the source.

[Example source](../examples/local_rag.py) ·
[MPNet](https://huggingface.co/sentence-transformers/all-mpnet-base-v2) ·
[MiniLM](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2) ·
[Qwen](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct)
