# Mixed search and synced writes on Linux x86-64

28 December 2026 · [All measurements](report.md) · [Reproduction guide](../../../docs/mixed-validation.md)

This v0.1.9 baseline compares the v0.1.8 tag (`9df280b`), the development
engine at `f616ee4` and Faiss CPU 1.16.1. The two Vector DB engine libraries
are byte-identical. The Python wrappers also match. The native extensions
differ only in their build paths and build IDs. The differences between
the Vector DB columns estimate run variation.

## Eight readers and one writer

Median mixed queries/s, followed by the candidate's per-query latency
in microseconds. The 12 primary rounds remain in the table.

| Rows | Recall target | v0.1.8 | Candidate | Faiss + log | Candidate p95 | Candidate p99 |
|---|---:|---:|---:|---:|---:|---:|
| 1M | 95% | 23,137 | 23,131 | 21,857 | 270 | 336 |
| 1M | 99% | 13,546 | 13,367 | 7,884 | 777 | 920 |
| 10M | 95% | 10,804 | 14,566 | 6,714 | 640 | 896 |
| 10M | 99% | 3,250 | 3,210 | 1,085 | 3,396 | 3,832 |

At the 99% target, the median within-round QPS change against v0.1.8
was +0.93% on 1M and −2.63% on 10M. Both descriptive bootstrap
intervals include zero. Against Faiss with the external writer, the
paired changes were +68.52% and +192.05%. On 1M at 95%, the paired
interval against Faiss includes zero.

The 10M, 95% comparison is sensitive to host load. Median full CPU
pressure was 9.0% during the eight-reader v0.1.8 windows and 2.7% for
the candidate. The primary +21.08% paired gap between identical engines
prompted a [72-round repeat](repeat10.jsonl). On the repeat, v0.1.8
reached 14,488 QPS, the candidate 14,449 QPS and Faiss with the external
log 7,863 QPS. Median full CPU pressure fell below 1% for both Vector DB
arms. The paired QPS change was +0.27% with a descriptive 95% interval
of −1.08% to +2.05%. Paired p95 and p99 changed +0.90% and +0.80%.
Paired changes are medians of within-round ratios. They can differ in sign
from a ratio of the displayed medians. The repeat used the same queries
and added 442,368 timed searches. It gives no evidence of an engine
throughput gain.

## Workload and checks

The [1M](1m.jsonl) and [10M](10m.jsonl) experiments used the original
[DEEP inputs and indexes](../../v0.1.8/linux-x64/inputs.sha256) and the
[previously calibrated search widths](../../v0.1.8/linux-x64-search/report.md#recall-at-10).
Both Vector DB builds and Faiss matched their own saved ranked IDs on
2,048 held-out queries. The inserted vectors come from a disjoint subset
of the public query file. All engines used 96-dimensional vectors and
returned the top ten IDs.

Each process had its own writable log copy. Vector DB readers searched a
pinned snapshot while one writer used the ordinary SDK batch call on that
store. The Faiss arm searched a separate, immutable HNSW graph while a
v0.1.8 writer synced an equal number of rows to its own log. Faiss rebuilt
its in-memory view of the appended tail only after readers stopped.
This comparison measures search alongside a durable writer. It provides
no native Faiss durability guarantee or live concurrent index-update rate.

For each size, one, four and eight readers ran at both targets. The three
arms ran one at a time in all six orders twice with the same shuffled
queries per round. Each cell had an excluded concurrent ranking check.
The primary run covered 432 timed windows, 884,736 searches and 3,024
synced four-row batches. Every window included acknowledgements while
readers were active. The final write could finish after the last search.
At eight readers on 1M and 95%, 45 of the candidate's 84 acknowledgements
arrived within the search interval. All 84 counted toward the elapsed time.
At 10M, every timed write finished while queries were in progress.

The runner used eight distinct physical reader cores and a ninth for
the writer, with private core scheduling, single-threaded BLAS, an 8 GiB
cgroup minimum, a 96 GiB maximum and zero swap. Other host work could
still contend for processor time, memory bandwidth and storage. Cgroup
CPU quota accounting was available on ancestors only. The measurements
retain every window, including those with high CPU pressure.

## Visibility and durability

Each log received 31 initial rows, 2,016 timed rows and two additional
single-row appends. An explicit refresh after 2,047 additions made the
last inserted ID searchable. The following two refreshes each exposed
one new row. On the candidate, the 2,048 and 2,049 measurements were
0.83 s and 3.61 s at 1M, and 13.37 s and 29.39 s at 10M. These are
single observations around the [deferred cache limit](../../../src/sdk.c#L358-L379).
Profile prefix validation, graph copying and sidecar persistence separately
before changing this behavior.

All three logs at each scale had the same full digest after reopening
in new processes. The runner verified the original prefix, row count,
inserted IDs, tags, vectors and duplicate rejection. The [quality replay](reopen.jsonl)
included all 2,049 inserted rows in the exact reference. Strict top-ten
recall for both Vector DB builds was 95.630% and 99.399% at 1M and
95.708% and 99.468% at 10M. Faiss also met both targets. These checks
cover normal synced writes and fresh-process reopening. The separate
[guest fault trials](../../v0.1.8/linux-x64-search/README.md#recovery)
cover disk exhaustion and simulated power loss on the unchanged engine.

The [build manifest](build.sha256) identifies the native builds and tools.
The [evidence manifest](evidence.sha256) covers the measurements and the
[70,000-row CI rehearsal](wide.md). The latter uses a synthetic corpus
and an exact-search reference. It exercises the larger visit table and
candidate list independently of these mixed workloads.

## CI rehearsal

The 70,000-row v0.1.8 comparison passed the three timing gates, with
matching ranked IDs at 100% synthetic recall. Separate 50,000-row runs
passed 30 SDK checks against [v0.1.8](sdk/v0.1.8/comparison.md) and
30 against [v0.1.6](sdk/v0.1.6/comparison.md). These ran on Linux with
Python 3.12, Java 21 and Node.js 24. The GitHub workflow uses its own
pinned toolchains. The [SDK manifest](sdk/sdk.sha256) covers both sets
of raw data and reports.

The smaller samples have limited precision. For example, Python mixed
QPS at ef 96 was 0.58% lower in 16 pairs and 3.27% lower in four
sustained pairs against v0.1.8. Java p95 at that width was 1.55% lower.
The standard flat-input row compares two input formats. Use the
[extended release profile](../../../docs/paired-soak.md) for equal-input
trials and stronger evidence on small changes.
