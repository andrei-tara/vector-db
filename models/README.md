# Blink-8M

[`blink-8m.vdbmodel`](blink-8m.vdbmodel) contains the vocabulary and float32
weights of Minish's Blink-8M model in Vector DB's packed format. It is
30,938,750 bytes and is tracked as a regular Git file.
[Upstream model card at the pinned revision](https://huggingface.co/minishlab/blink-8M/tree/ba7762055430a762ddaa820f27ce1595a8832783) ·
[Model license](blink-8m.LICENSE)

The file was generated with `vector-db pack-model` from the pinned revision
`ba7762055430a762ddaa820f27ce1595a8832783`. The original asset hashes are recorded
in the [Rust reference fixture](../tests/fixtures/blink-rust-0.6.1.json).
The packed file preserves all 30,000 × 256 model weights without quantization.

From this directory, verify the file with `shasum -a 256 -c blink-8m.vdbmodel.sha256`.
CMake checks the same checksum when embedding the model.
[Build and run offline](../docs/native-text-search.md#build-with-embedded-blink-8m)
