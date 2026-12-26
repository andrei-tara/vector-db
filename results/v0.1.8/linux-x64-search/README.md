# Search optimization on Linux x86-64

26 December 2026 · [Timings and paired changes](report.md) · [Reproduce the comparison](../../../docs/scale-validation.md#reproduce-the-optimized-search-comparison)

The optimized build is `2d8b8f04bf04cdb4bff28c481fde9217b9d2e6dd`.
The baseline is v0.1.7 (`b7c8463d88a066758bd4dffdae02ee6a02e4f483`).
The third engine is Faiss CPU 1.16.1. The [earlier run](../linux-x64/README.md)
measured two builds of the original engine. The comparisons below use
fresh paired measurements with v0.1.7 on the same host.

## Eight readers

Each cell shows median QPS / p95 µs / p99 µs from the main 12-round
comparison. The last column uses the median of within-round changes versus
v0.1.7 in the same order.

| Rows | Target | v0.1.7 | Optimized | Faiss 1.16.1 | Paired change |
|---|---:|---:|---:|---:|---:|
| 1M | 95% | 29,907 / 315 / 604 | 38,514 / 246 / 359 | 20,644 / 434 / 987 | +17.85% / −18.27% / −23.13% |
| 1M | 99% | 9,324 / 1,080 / 1,734 | 12,847 / 796 / 1,078 | 7,879 / 1,245 / 1,529 | +35.69% / −25.45% / −22.80% |
| 10M | 95% | 16,000 / 674 / 735 | 19,232 / 522 / 576 | 8,552 / 1,148 / 1,255 | +19.54% / −23.31% / −22.72% |
| 10M | 99% | 2,673 / 4,137 / 4,492 | 3,723 / 2,944 / 3,211 | 1,186 / 8,658 / 9,207 | +38.63% / −28.64% / −28.22% |

At 99% recall the paired throughput gain ranged from 35.69% to 41.36%
across both scales and all three reader counts. The p95 and p99 intervals
at this target all favored the candidate. At 95% recall all primary
medians also favored the candidate. The 1M p99 intervals for one and
eight readers included zero. Full CPU pressure reached 19.30% in one
1M window, so we scheduled a longer eight-reader check before drawing
conclusions about tail latency.

The [36-round repeat](report.md#additional-1m-run-with-eight-readers)
ran with lower median CPU pressure. At 99% recall, the optimized build
reached **14,798 QPS, 712 µs p95 and 776 µs p99** versus 10,771 QPS,
969 µs and 1,043 µs for v0.1.7. Faiss measured 8,725 QPS, 1,140 µs
and 1,212 µs. Paired changes versus v0.1.7 were +37.33%, −26.56% and
−25.19%. At 95% they were +15.88%, −14.76% and −15.12%. All six repeat
intervals favored the optimized build.

## What changed

[Sampling v0.1.7](native-profile.txt) at 1M with ef 394 put 965 of 1,480 native samples in
`search_layer`, including visit checks and vector prefetches. The search
used two heaps at that breadth. Trials on calibration queries compared
several prefetch, visit tracking and candidate list variants.

- For more than 65,536 rows the engine now groups 32 visit flags and their
  shared generation in one 64-bit word. The generation changes on each
  search. A stale word starts empty on first touch. This avoids clearing a
  large bitmap on every query. The visit array falls from 4 MB to 250 kB at
  1M and from 40 MB to 2.5 MB at 10M per reader. This is the size of the
  visit array alone. Smaller indexes retain byte generations.
- SIMD search on 96-dimensional vectors with 32-bit row indices can now
  keep up to 1,536 candidates in a sorted list. The previous limit was 256.
  The list tracks both pending and expanded rows and can prefetch the next
  candidate's graph links. For ef above 256 the reader reuses a 24 KiB
  allocation. The local stack buffer stays at 256 entries. Larger searches
  still use the heap implementation. The width limit for 256 dimensions
  stays at 64.
- The engine changes are confined to `src/hnsw.c`. File formats, search
  breadth selection, distance calculations and sync operations are unchanged.

## What was measured

The [1M run](1m.jsonl), [10M run](10m.jsonl) and [eight-reader repeat](repeat1.jsonl)
used the [same indexes and query splits](../linux-x64/inputs.sha256) as the
[initial baseline](../linux-x64/README.md#workload-and-isolation) on the same
[host](../linux-x64/environment.txt). Pilots used calibration queries only. Each engine
calibrated separately on 2,048 queries. At both sizes the complete
calibration curves, selected ef, ranked top-10 ID digests and held-out recall
match between the Vector DB builds. Both strict overlap and tie-aware recall
met each target. The Faiss index is independent of the Vector DB graph.
Faiss participated only in read comparisons.

A window includes 2,048 held-out searches divided among the Python readers.
The three engines ran serially in all six orders twice per target and reader
count, following two excluded warm-up rounds. The 432 primary timed windows
contain 884,736 searches. The repeat adds 216 windows and 442,368 searches.
It uses 36 rounds per target and the same queries, so it measures timing
variation on that workload. Pairing uses the same query order within each
round. Ratios of medians can differ from the median paired change.

Each timing job used CPUs 24–31 on distinct physical cores, a private Linux
core scheduling cookie, an 8 GiB memory minimum, a 64 GiB maximum and no swap.
Only one benchmark job ran at a time. Other host activity still shared CPU
time and memory bandwidth. All windows remain in the results. Compare the
engines within a run. The [report](report.md#resource-checks) includes
measured CPU pressure. The kernel exposed CPU quota counters on the parent
cgroup, with only memory and process controllers delegated to the jobs.
The runner defaults a missing quota counter to zero. After the runs,
the parent and its ancestors showed no quota and zero throttling events.

## Recovery

Both builds passed all [24 fault trials](recovery.jsonl) across 54 guest
boots using the [same guest design](../linux-x64/README.md#recovery). A power
cut after the second acknowledgement preserved 8,448 rows. A cut during
the second batch discarded 3,280,896 pending bytes and preserved the first
256 acknowledged rows. Disk exhaustion left 266 complete rows and an
80-byte tail, including when the guest explicitly synced that tail before
a cut. After reclaiming space, reconciling IDs and retrying the 8,182
missing rows, a fresh guest verified 8,448 intact rows. Every recovery
checked IDs, tags, payloads, lookup, duplicate rejection and a new append.

The tests used a private 48 MiB ext4 disk and abrupt KVM guest shutdown
with volatile block writes discarded. They do not establish physical
controller behavior or guarantee that a failed batch is atomic.

## Smaller workloads and correctness

[All 30 standard checks](sdk/checks.md) passed on the earlier 50K fixture
using the repository's CI thresholds. The preliminary SDK wrapper stopped
after writing the samples because the individual cgroup did not expose a
CPU quota counter. We verified the parent counters and sample counts,
then ran the unmodified checker on those files. The short and sustained
control sizes are smaller than the release suite.

- [Python mixed search](sdk/mixed.jsonl) measured +0.95% and +2.26% QPS
  at 95% and 99% targets across 48 pairs. Concurrent writer batches/s
  changed −0.71% and +0.33%. The [sustained series](sdk/sustained.jsonl)
  had only four pairs per target.
- [Equal-input writes](sdk/equal.json) compared 240 pairs of synced
  512-row batches for each format. Median time changed −1.60% in Python,
  +0.11% in Node and +0.12% in Node with flat inputs. Each series verified
  the resulting log digests. The standard check's flat row compares two
  input formats, so use the equal-input control for a version comparison.
- [Java](sdk/java.jsonl) p95 rose 2.61% at ef 96 in 16 pairs. In the
  [240-pair follow-up](sdk/java240.jsonl), the change was +0.10%
  (95% paired bootstrap interval −1.66% to +1.35%) and p99 changed −0.47%.
  At ef 34 p95 changed −0.06%. The [48-pair Node run](sdk/node.jsonl)
  measured p95 changes of +0.01% and +0.50%. These controls do not rule
  out small differences.
- [All five CTest groups](ctest.log) passed on Linux and macOS. The
  workspace test also passed locally under AddressSanitizer and
  UndefinedBehaviorSanitizer. Its synthetic paths exercise repeated visits,
  the 65,536-row boundary, partial words, filters and switching between the
  local list, the reusable list and heaps.

The [build manifest](build.sha256) records the libraries, Python bindings,
source and runner hashes. Paths are relative to the experiment directory.
The test-enabled candidate library matched the timed library byte for byte.
The [result hashes](evidence.sha256) cover the three timing logs and the
guest transcripts. A [separate manifest](sdk/sdk.sha256) covers the 50K controls.
