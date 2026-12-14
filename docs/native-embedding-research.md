# Native text embeddings for Vector DB

The quickest strictly C implementation is a retrieval-trained static encoder. Tokenize the text, gather one learned row per token, pool those rows, and L2-normalize the result. The quickest way to validate contextual retrieval quality from C is a small pre-exported ONNX encoder. ONNX Runtime has a C API and a C++ implementation. A standalone executable can use that API without a Python runtime. [ONNX Runtime C API](https://onnxruntime.ai/docs/get-started/with-c.html)

Start with `static-retrieval-mrl-en-v1` at 256 dimensions as a pure-C candidate and use MiniLM INT8 as the contextual reference. Promote either profile based on relevance and latency on representative queries. The native probe below found an orders-of-magnitude latency gap and a smaller but observable difference in retrieval quality on eight questions.

## What the research supports

| Approach | What it buys | How it fits Vector DB |
| --- | --- | --- |
| Retrieval-trained static embeddings | Inference reduces to token lookup, accumulation, and normalization. Model2Vec distills a Transformer into a word or subword table. Wada et al. independently showed how refinement and distillation improve vectors that are averaged at inference. | Small C implementation, fast for short queries and bulk ingestion. Test paraphrases, negation, and shared vocabulary with different intent. [Model2Vec](https://huggingface.co/blog/Pringled/model2vec) · [Wada et al., EMNLP 2025](https://aclanthology.org/2025.emnlp-main.316/) · [Static retrieval model](https://huggingface.co/sentence-transformers/static-retrieval-mrl-en-v1) |
| Compact contextual encoders | MiniLM compresses attention through distillation. E5 trains directly for transferable text retrieval with contrastive pretraining. BGE-small is another compact retrieval model with a published ONNX artifact. | Use a persistent native runtime and compare MiniLM INT8 with BGE-small or E5-small on our queries. Keep each model's input conventions and pooling recipe with its assets. [MiniLM](https://arxiv.org/abs/2002.10957) · [E5](https://arxiv.org/abs/2212.03533) · [BGE-small model card](https://huggingface.co/BAAI/bge-small-en-v1.5) |
| Newer efficient multilingual encoders | Bekko a8m reports under 8M active parameters and a 124 MiB ONNX artifact. Its authors report 1.6× the CPU speed of multilingual E5-small on their x86 test. | A candidate for English and Romanian retrieval if a smaller English encoder misses useful results. Benchmark it on our Apple M4 and x86 targets before choosing it. [Bekko preprint](https://arxiv.org/abs/2607.25180) |
| Shorter embeddings trained for truncation | Matryoshka training makes prefixes usable at multiple dimensions. A smaller prefix cuts vector bytes and scoring work. It does not automatically cut the contextual model's forward pass. | Test 128 and 256 as separate profiles for the static model and normalize after choosing the prefix. Recalibrate each index. [Matryoshka Representation Learning](https://arxiv.org/abs/2205.13147) |

ModernBERT is useful when long input or high-throughput batching matters. Its paper improves the encoder design, including alternating local and global attention and support for unpadded inputs. Treat those results as reasons to benchmark a newer model, with kernels and hardware held constant in our own tests. Qwen3-Embedding is a quality reference for multilingual and code retrieval. Its smallest published configuration is 0.6B parameters, so it belongs in the quality comparison. [ModernBERT](https://arxiv.org/abs/2412.13663) · [Qwen3 Embedding](https://arxiv.org/abs/2506.05176)

### CPU implementation choices

- **Tokenizer.** Start with the pinned BERT WordPiece tokenizer. Match the reference's Unicode normalization, lowercase and accent behavior, punctuation splitting, unknown tokens, truncation, and special tokens. A trie avoids repeated string searches. LinMaxMatch adds failure links for linear-time tokenization if profiling identifies it as a substantial cost. `utf8proc` supplies C Unicode primitives. Token-ID parity still needs model-specific tests. [Fast WordPiece Tokenization](https://aclanthology.org/2021.emnlp-main.160/) · [utf8proc](https://github.com/JuliaStrings/utf8proc)
- **Static inference.** Load the table once and reuse caller-owned scratch. Accumulate contiguous rows with a portable loop that the compiler can vectorize. If the 256-dimensional profile passes relevance tests, pack that trained prefix into a 29.8 MiB FP32 table. The original 30,522 × 1,024 FP32 table is about 119 MiB. Measure lookup, tokenization and pooling separately before adding explicit NEON or AVX2 kernels or table quantization.
- **Contextual inference.** Start with a single warm ONNX session per model. Compare target-specific INT8 with FP32 on each target CPU. Keep model loading and weight preparation out of the query path. Experiment with length-bucketed batches for ingestion and tune threads separately for interactive latency. An ARM64 INT8 export and several x86 exports are already published for MiniLM. Quantization behavior depends on the execution provider, CPU and graph. [MiniLM ONNX files](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/main/onnx) · [ONNX Runtime quantization](https://onnxruntime.ai/docs/performance/model-optimizations/quantization.html) · [Thread management](https://onnxruntime.ai/docs/performance/tune-performance/threading.html)

## Measured C probe on Apple M4

The probe used an ASCII WordPiece implementation and pinned model assets. The timed interval includes tokenization, inference or static lookup, pooling, and normalization. It excludes model loading and vector search. Each process uses one inference thread and collects 256 warm measurements over eight short questions. The table reports the median of five process-level p95s. The probe also used Vector DB's `vdb_exact` on eight documentation passages. The expected result for each question was labeled by hand.

| Profile | Dimensions | p95 encode | p95 range across processes | Expected passage ranked first |
| --- | ---: | ---: | ---: | ---: |
| Static FP32, 128-dimensional prefix | 128 | 5 µs | 4–7 µs | 3/8 |
| Static FP32, 256-dimensional prefix | 256 | 5 µs | 4–5 µs | 5/8 |
| MiniLM FP32 | 384 | 5.16 ms | 4.89–6.41 ms | 6/8 |
| MiniLM ARM64 INT8 | 384 | 1.76 ms | 1.71–2.11 ms | 6/8 |

MiniLM INT8 reduced median p95 by about 2.9× and produced the same eight top-ranked IDs as FP32 in every run. Static inference used the full table on disk and accessed only the chosen prefix. The retrieval fixture is a diagnostic with eight hand-labeled cases. The timing figures apply to short ASCII inputs on this host. The standalone static build linked only macOS's system library and passed the fixture with AddressSanitizer and UndefinedBehaviorSanitizer enabled. [Published static weights](https://huggingface.co/sentence-transformers/static-retrieval-mrl-en-v1/tree/f60985c706f192d45d218078e49e5a8b6f15283a/0_StaticEmbedding) · [Published MiniLM weights](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/d83dd3760b5bfe921f2fe125446b17bf0b7eda8c/onnx) · [ONNX Runtime 1.23.2](https://github.com/microsoft/onnxruntime/releases/tag/v1.23.2)

The local workspace contains `build/embedding-research/probe.c`, the pinned assets, and `run-1.txt` through `run-5.txt`. Build and run the static probe from the repository root with the following commands.

```sh
cc -std=c17 -O3 -DSTATIC_ONLY -Isrc \
  build/embedding-research/probe.c src/search.c -lm \
  -o build/embedding-research/probe-static
(cd build/embedding-research && ./probe-static)
```

### Faster token lookup with the same weights

A second C probe replaced binary search with a prebuilt vocabulary hash table
and classified and lowercased ASCII bytes through lookup tables. It kept the
same greedy WordPiece segmentation, weights, and normalization. It checked
token-ID parity for the ASCII vocabulary entries and bit-for-bit vector parity
for the eight questions and eight passages.

| Warm workload, 256 dimensions | Original p95 | Hash lookup p95 | Hash lookup and packed rows p95 |
| --- | ---: | ---: | ---: |
| Eight short questions | 4.458 µs | 0.625 µs | 0.667 µs |
| Eight documentation passages | 13.042 µs | 2.208 µs | 2.458 µs |

Each value is the median p95 over five passes of 8,192 observations per
variant and workload. The three variants alternated within each observation.
The warm microbenchmark repeatedly used the same sixteen ASCII texts. It
excludes vector search. Packing the 256-dimensional prefix reduces the
table footprint from about 119 MiB to 29.8 MiB. The packed table provided
little additional speed on this workload. The local workspace contains
`build/embedding-research/probe-fast.c` and `fast-results.txt`.

Flower's Encoders is a useful external reference for the same static model.
Its authors report about 525,000 single-query encodes per second and 4.5 million
batched encodes per second on an M4 Mac mini. Those figures use a different
workload and measure throughput. FSE reports additional large-batch results
with several compatible models and worker counts. Lattice offers a different
model to evaluate, with a roughly 8 MB INT4 artifact at 512 dimensions and
promising author-reported retrieval scores. Check that its quality holds on
our labeled corpus before choosing it. [Flower benchmark](https://www.flowercomputer.com/posts/fast-static-embedding/) ·
[FSE benchmarks](https://github.com/oborchers/Fast_Sentence_Embeddings#speed-first) ·
[Lattice report](https://huggingface.co/blog/erikkaum/lattice-blog)

### Faiss comparison on SciFact

A native C harness used the same 256-dimensional static encoder with hash
WordPiece lookup for Vector DB and Faiss 1.13.2. Both engines searched the
same 5,183 normalized title-and-abstract vectors for all 300 SciFact test
queries. Text outside printable ASCII was replaced with spaces for the
prototype tokenizer. Both used squared L2 and one search thread on Apple M4.
The harness called Faiss through its C API. [SciFact dataset](https://github.com/beir-cellar/beir#datasets) ·
[Faiss C API](https://github.com/facebookresearch/faiss/tree/v1.13.2/c_api)

| Search | Engine | `efSearch` | Neighbor recall@10 | SciFact nDCG@10 | Search p95 | Encode + search p95 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Exact | Vector DB | — | 100.00% | 0.573 | 148.5 µs | 153.6 µs |
| Exact | Faiss Flat | — | 100.00% | 0.573 | 81.8 µs | 87.0 µs |
| HNSW near 95% | Vector DB | 36 | 94.97% | 0.541 | 57.3 µs | 61.7 µs |
| HNSW near 95% | Faiss HNSWFlat | 46 | 94.97% | 0.542 | 26.1 µs | 29.9 µs |
| HNSW at 99% | Vector DB | 96 | 99.07% | 0.567 | 108.4 µs | 113.3 µs |
| HNSW at 99% | Faiss HNSWFlat | 136 | 99.03% | 0.562 | 68.0 µs | 73.4 µs |

The exact searches returned the same ordered top ten for all 300 queries.
Both HNSW indexes used `M=12` and construction breadth 96. Neighbor recall
measures overlap with the exact top ten. The nDCG scores use the SciFact
relevance judgments. Encoding p95 was 5.8–8.3 µs across the six measured
configurations. The reported timings are medians of pass-level p95s across
five passes per process and three process runs. Each pass measured all
300 queries after warmup. Encode + search p95 was timed per request with
the model and index open. Dataset preparation and index construction
were outside the timed intervals. The C harness and raw results are in
`build/embedding-research/faiss-compare/` in this workspace.

Vector DB's p95 search latency was 1.6–2.2× Faiss's in this text workload. The
[DEEP10M comparison](performance.md#five-engine-deep10m-comparison) is a
separate search-only workload on 10 million image vectors. There, Vector DB
and Faiss measured 0.52 and 0.60 ms at 95% recall, and 1.79 and 1.73 ms
at 99%, respectively.

#### Distance profiling and optimization

Stage timers showed that screening dominated the exact scan. HNSW spent
most of its time screening and scoring candidates, with ordered
double-precision sums the largest single stage at 99% recall. Faiss
computes squared L2 in float32 and batches four neighbor evaluations in
its HNSW traversal. [Faiss distance implementation](https://github.com/facebookresearch/faiss/blob/v1.13.2/faiss/utils/distances_simd.cpp) ·
[Faiss HNSW traversal](https://github.com/facebookresearch/faiss/blob/v1.13.2/faiss/impl/HNSW.cpp)

The C screen now reduces its float32 lanes with pairwise sums, uses longer
blocks for vectors of at least 256 dimensions, and screens neighbors during
upper-layer query descent. It uses the padded cutoff to discard candidates
and still computes the ordered double sum for survivors. In the instrumented
exact scan, mean screening time fell from 88.2 to 52.6 µs per query.
HNSW performed about 51 fewer full distance calculations per query at
either recall setting.

| Search | Recall@10, Vector DB / Faiss | Vector DB search p95, before → after | Faiss search p95 | Vector DB encode + search p95, before → after | Faiss encode + search p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Exact | 100.00% / 100.00% | 149.9 → 109.3 µs | 80.5 µs | 155.7 → 116.0 µs | 86.6 µs |
| HNSW near 95% | 94.97% / 94.97% | 61.0 → 47.5 µs | 25.2 µs | 66.3 → 52.5 µs | 28.8 µs |
| HNSW at 99% | 99.07% / 99.03% | 112.0 → 99.0 µs | 68.3 µs | 117.8 → 104.0 µs | 73.3 µs |

The C harness ran the baseline, optimized build, and Faiss in the same
process, rotated their measurement order, and reported the median p95 from five
warm passes per build across three processes. Stage instrumentation was
used in separate runs. Before and after, all 7,500 Vector DB comparisons
across exact search and 24 HNSW settings returned identical ordered IDs
and bit-for-bit squared distances. Exact search also matched Faiss's
ordered IDs for all 300 queries. The paired harness, profiles and raw
timings are in `build/embedding-research/faiss-compare/` locally.

#### Which Faiss optimizations matter on SciFact

Faiss 1.13.2's one-query CPU exact path scans contiguous float32 vectors
and keeps a small top-k heap. Its squared L2 kernel lets the compiler
reorder the sum, so ARM64 can do fused multiply-adds in several independent
SIMD accumulators and combine them at the end. The disassembly of the
benchmark build confirms these instructions. Faiss uses this same style
of arithmetic in HNSW and can score four neighbors in one pass over the
query. [Exact search dispatch](https://github.com/facebookresearch/faiss/blob/v1.13.2/faiss/utils/distances.cpp#L815-L844) ·
[Squared L2 kernels](https://github.com/facebookresearch/faiss/blob/v1.13.2/faiss/utils/distances_simd.cpp#L219-L318) ·
[HNSW neighbor loop](https://github.com/facebookresearch/faiss/blob/v1.13.2/faiss/impl/HNSW.cpp#L655-L734)

A local research build switched individual optimizations off after building
one Faiss graph. Each variant searched the same 300 pre-encoded SciFact
queries on one Apple M4 thread. These are search-only p95 values, reported
as the median across five passes in each of five processes.

| Faiss variation | Exact | HNSW at 94.97% recall@10 | HNSW at 99.03% recall@10 |
| --- | ---: | ---: | ---: |
| Default SIMD float32 | 85.8 µs | 24.8 µs | 68.6 µs |
| One neighbor at a time, same fast float32 kernel | — | 26.3 µs | 73.0 µs |
| Visited-table prefetch disabled | — | 23.9 µs | 68.4 µs |
| Ordered float32 accumulation | 464.2 µs | 76.3 µs | 181.0 µs |
| Ordered float64 accumulation, float32 result handler | 521.6 µs | 88.3 µs | 204.0 µs |

Changing the accumulation order had the largest measured effect. All
variants returned the same ordered top ten as the Faiss default for their
search setting. HNSW also reported the same mean distance and hop counts
across variants, so the timings reflect the cost of doing the same
traversal work. The four-neighbor kernel saved roughly 6% of HNSW p95 on
this fixture. Visited-table prefetch showed no consistent benefit here.
The graph, queue, and stopping rule were held fixed in the experiment.
The C harness, Faiss research patch, and raw runs are in
`build/embedding-research/faiss-compare/faiss-research/` locally.

#### Four-row SIMD search in Vector DB

The 256-dimensional ARM64 path scores four rows together. Exact search
screens their first 224 coordinates and reads the remaining 32 for rows
that could still enter the top k. HNSW scores neighbor batches with SIMD
and compares conservative distance intervals. It uses ordered double
arithmetic when two intervals overlap and for every reported distance.
The graph layout, construction, and cache format are the same.

| Warm search | Recall@10, Vector DB / Faiss | Vector DB before → after p95 | Faiss p95 |
| --- | ---: | ---: | ---: |
| Exact | 100.00% / 100.00% | 110.0 → 79.3 µs | 81.9 µs |
| HNSW near 95% | 94.97% / 94.97% | 46.4 → 29.3 µs | 25.7 µs |
| HNSW near 99% | 99.07% / 99.03% | 91.7 → 67.9 µs | 67.6 µs |

Each engine ran warm passes in turn on one Apple M4 thread. The numbers
are the median of five process-level p95s, each measured over five
passes through the 300 queries. Encode-and-search p95 after the change
was 83.5, 33.3, and 71.4 µs for Vector DB. Faiss measured 86.1, 29.8, and
72.7 µs in the same order.

A second run interleaved engines for each query and used user-initiated
thread QoS. Vector DB and Faiss measured 82.5 and 125.0 µs for exact
search, 38.3 and 37.3 µs near 95% recall, and 85.1 and 99.7 µs near
99% recall. Results depend on how the engines share the machine during
the run. Use the separate warm passes for the steady-state comparison.

All 7,500 before-and-after SciFact comparisons across exact search and
24 HNSW settings matched ordered IDs and bit-for-bit distances. All 300
exact top-ten ID lists also matched Faiss. A separate C differential check
matched 2,268 comparisons across dimensions 31–4,096 with filters, ties,
and extreme finite coordinates. Raw timings and the interleaved harness
are in `build/embedding-research/faiss-compare/simd-final/` locally.

#### A sorted candidate list for low-ef HNSW

At `ef=36`, stage timers put the previous mean base-layer time at
21.2 µs per query. Distance scoring took 7.6 µs and candidate admission
took 6.7 µs within that total. The ARM64 path now uses one sorted candidate
list for 256-dimensional searches with compact neighbor IDs and
`ef <= 64`. The list tracks expanded candidates and drops candidates
outside the best `ef`. Once a candidate falls outside that set, it ranks
after the worst retained candidate and the previous frontier walk would
stop before expanding it.

The new list visited the same mean 37.3 nodes and scored the same mean
460.5 neighbors per query at `ef=36`. In a separate instrumented run,
mean base-layer time fell to 16.8 µs, admission to 5.0 µs, and result
assembly from 1.9 to 1.1 µs.

| Warm HNSW comparison | Vector DB / Faiss recall@10 | Vector DB before p95 | Vector DB after p95 | Faiss p95 |
| --- | ---: | ---: | ---: | ---: |
| Matched near 95%, `ef=36/46` | 94.97% / 94.97% | 32.2 µs | 22.5 µs | 27.5 µs |
| Both above 95%, `ef=37/47` | 95.27% / 95.13% | 35.0 µs | 22.8 µs | 27.5 µs |
| Near 99%, `ef=96/136` | 99.07% / 99.03% | 70.4 µs | 71.2 µs | 71.0 µs |

The C harness used the same 300 test queries, encodings, graphs, and
single-threaded Apple M4 setup. Each number is the median of five
process-level p95s, with five warm passes over the queries per process.
At matched recall, the encode-and-search p95 was 27.5 µs for Vector DB
and 31.1 µs for Faiss. All 7,500 before-and-after comparisons across
exact search and the 24 HNSW settings matched ordered IDs and bit-for-bit
distances. The local stage profiles and raw timing runs are in
`build/embedding-research/faiss-compare/hnsw95/`.

## Integration into Vector DB

```mermaid
flowchart LR
    Text[UTF-8 query] --> Token[Model-specific tokenizer]
    Token --> Enc[Resident C embedding backend]
    Enc --> Vec[Normalized float32 vector]
    Vec --> Plan[Existing filter-aware planner]
    Plan --> Exact[Exact search]
    Plan --> Graph[HNSW]
```

1. **Use a small C encoder interface.** Load a read-only model once and give each worker reusable scratch. Return a normalized float32 vector into a caller-provided buffer. Support single queries first, then add a batch entry point for ingestion. A static build should link as ordinary C17. An optional contextual build can use ONNX Runtime through CMake. All application code stays in C.
2. **Keep one embedding profile per index.** A profile records the weights and tokenizer digests, encoder and revision, pooling, query/document prefixes, truncation, normalization, and output dimension. A versioned store header can persist the profile digest under its existing checksum design. Read legacy vector-only files as usual and require a matching profile for text ingestion and querying. Explicitly re-embed into a new file on a model change. Include the new header in the log fingerprint so cache identity follows the store. [Store and cache design](architecture.md#storage-and-recovery)
3. **Reuse ingestion, read sessions, and the planner.** A text-aware CLI would embed first and then call the existing vector functions. Split vector query execution from CSV parsing so the text path passes a `float *` directly. Keep the encoder and search workspace loaded for the life of a read session. For a write, compute the embedding before acquiring the storage lock and validate the profile under the lock. With unit vectors, squared L2 yields the cosine ranking up to rounding. Refit planner policies on vectors from each profile. [C interfaces](../src/vdb.h) · [CLI](../src/main.c) · [Planner](../src/planner.c)
4. **Validate relevance and search accuracy independently.** Compare models through exact retrieval on labeled questions. Use nDCG@10 and passage Recall@10 on documentation questions plus public BEIR workloads such as SciFact and FiQA. Add Romanian queries if multilingual support matters. Then measure HNSW Recall@10 against exact neighbors for each model. Time tokenization, encode, search, and end-to-end p50/p95 separately. Report batch throughput, warm and cold behavior, and memory on macOS, Linux, and Windows. Validate C token IDs and output vectors against pinned reference fixtures before enabling the text CLI. [BEIR](https://arxiv.org/abs/2104.08663) · [MTEB](https://arxiv.org/abs/2210.07316) · [MMTEB](https://arxiv.org/abs/2502.13595)

## First implementation slice

Build the static 256-dimensional path in C with UTF-8 tokenizer parity, a validated local model bundle, and a C `embed` command. Connect it to a tiny text-ingest and text-search example that uses the actual store and read-session paths. Keep the contextual C probe as the quality and latency reference. Use the labeled benchmark to decide which profile to offer as the default.
