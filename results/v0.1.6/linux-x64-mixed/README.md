# Python search during concurrent durable writes

On December 24, 2026, we compared v0.1.6 (`90acbbd`) with v0.1.5
(`c54e834`) and the [previous v0.1.6 build](../linux-x64-bindings/README.md)
(`59dc115`) on Linux x86-64. At 99% recall, the earlier short mixed result of
−2.19% against v0.1.5 became **+8.81%** in 96 fresh pairs. Median search
p95 fell from 116.33 to 107.53 µs. Both writers completed about 455 synced
batches per second.

The only production change since `59dc115` is in
[HNSW search](../../../src/hnsw.c). While scoring one row the CPU can
start fetching the next unexpanded row's metadata and links. A newly
discovered closer neighbor still takes priority. The writer, distance
calculation, graph format and search settings stayed the same. In the Linux build,
only the HNSW object differed among the compiled SDK, Python extension and
Node.js addon C objects.

Across 24,576 additional local searches under AddressSanitizer and
UndefinedBehaviorSanitizer, the previous and new builds returned identical
hit counts, IDs and distances. The regression test also compares the
96- and 256-dimensional searches with a scalar heap search on the same
vectors before zero padding, including tags and both graph layouts.

## Mixed read/write trials

The first four rows compare with v0.1.5. The last two compare directly
with `59dc115` using fresh processes. Each arrow goes from the specified
baseline to `90acbbd`. Compare builds within a row because host load varied.

| Trial and baseline | Recall@10 | Median QPS | Paired QPS change (95% interval) | Faster pairs | Approx. batches/s |
|---|---:|---:|---:|---:|---:|
| Short vs. v0.1.5 | 95.107% | 27,616 → 28,880 | +7.36% (+4.39 to +10.17%) | 66/96 | 461.3 → 458.2 |
| Short vs. v0.1.5 | 99.019% | 12,316 → 13,472 | +8.81% (+4.87 to +14.27%) | 65/96 | 455.2 → 454.9 |
| Sustained vs. v0.1.5 | 95.107% | 24,551 → 27,523 | +10.82% (+7.31 to +17.08%) | 11/12 | 447.9 → 450.3 |
| Sustained vs. v0.1.5 | 99.019% | 11,625 → 12,901 | +11.34% (+6.32 to +15.38%) | 12/12 | 451.1 → 452.6 |
| Short vs. previous build | 95.107% | 29,652 → 30,507 | +5.18% (+0.20 to +8.43%) | 57/96 | 461.4 → 460.5 |
| Short vs. previous build | 99.019% | 13,346 → 14,240 | +9.24% (+6.78 to +11.15%) | 73/96 | 458.5 → 458.1 |

The direct comparison with `59dc115` measured a 9.24% throughput gain at
99% recall and 7.54% lower search p95 (107.46 → 101.78 µs). Both writers
completed about 458 batches per second. This isolates the change from the
earlier Python and Java binding work.

The reader searched a fixed 50,000-row snapshot. A second Python thread
appended eight distant vectors per batch and waited two milliseconds after
each sync. A short window ran 2,048 queries. Sustained windows ran full
passes for at least five seconds per build. Across those windows the
workers ran 4,575,232 searches and appended 859,960 rows.
Both checked the original snapshot again, reopened the log, verified the
row count and met both recall targets after refreshing. The new build
won all 12 sustained pairs at 99% recall. Its p95 was 8.90% lower
(95% interval from 6.12% to 11.39% lower).

The last column estimates concurrent load from inserted rows divided by
eight and elapsed search time. It includes a batch completed just before
timing and may include a batch that finished immediately afterward.
A faster search can finish a short window with fewer total writes.

## Control and pilot

Before changing the code we repeated the comparison of `59dc115` with
v0.1.5. The interval at 99% included zero, so the earlier 2.19% dip may
reflect run-to-run variation. The pilot then compared `90acbbd` with
`59dc115`. These samples are separate from the main and follow-up trials.

| Trial and baseline | Recall@10 | Median QPS | Paired QPS change (95% interval) | Faster pairs | Approx. batches/s |
|---|---:|---:|---:|---:|---:|
| Previous build vs. v0.1.5 | 95.107% | 21,446 → 20,964 | -0.11% (-6.91 to +5.16%) | 20/40 | 452.5 → 455.1 |
| Previous build vs. v0.1.5 | 99.019% | 9,418 → 9,270 | +0.76% (-5.30 to +3.21%) | 21/40 | 449.2 → 450.8 |
| Pilot vs. previous build | 95.107% | 23,601 → 24,686 | +3.15% (-1.24 to +7.39%) | 21/32 | 455.8 → 455.1 |
| Pilot vs. previous build | 99.019% | 10,362 → 11,491 | +10.60% (+4.91 to +22.31%) | 25/32 | 451.9 → 452.4 |

## Search throughput against Faiss

Median Python queries per second across 30 interleaved rounds per target
after two warm-up rounds. The last two columns count individual queries in
batches of 32. All clients used a single thread and their public result types.
Index construction was excluded. The fixture contained 50,000 DEEP vectors
of 96 dimensions and 2,048 queries with exact top-ten ground truth.

| Recall target | SDK recall | Faiss recall (ef) | v0.1.5 | v0.1.6 | Faiss | v0.1.6 batch | Faiss batch |
|---|---:|---:|---:|---:|---:|---:|---:|
| 95% | 95.107% | 95.142% (36) | 26,105 | 27,775 | 16,206 | 28,984 | 18,072 |
| 99% | 99.019% | 99.004% (89) | 12,113 | 13,630 | 8,353 | 13,494 | 8,517 |

The single-query medians were 1.71× and 1.63× those of Faiss. Compared
with v0.1.5, the paired change at 95% recall was +3.19% with an interval
including zero. At 99% recall it was +12.95% (+3.52% to +20.89%).

Both SDKs used reordered HNSW with ef 34 and 96. Faiss 1.16.1 used
IndexHNSWFlat with the same M=12 and efConstruction=96. The chosen Faiss
efSearch values met the targets and the immediately lower values missed.
Tuning and timing used the same queries. Both SDKs matched every ranked ID
and squared distance at both settings in Python, Node.js and Java.

## Durable writes and refresh

| Operation | Median ms | Paired time change (95% interval) |
|---|---:|---:|
| Python rows | 0.370 → 0.256 | -30.75% (-31.51 to -29.55%) |
| Node.js rows | 0.261 → 0.266 | +0.15% (-1.38 to +1.15%) |
| Node.js rows → flat | 0.287 → 0.215 | -19.49% (-24.32 to -15.53%) |
| Reordered refresh | 106.183 → 71.643 | -33.11% (-35.07 to -29.10%) |

The write trial compared 48 pairs of 512-row batches. The Node.js flat
trial changed the input representation as well. The resulting log files
matched byte for byte. Refresh used 16 pairs after 100 inserts each.

In an instrumented macOS build, 32 successful Python batches made exactly
32 calls to `fsync`. A duplicate left the file unchanged. Python surfaced an
injected sync error, reopening exposed a complete frame, retrying the same
IDs was rejected and the next batch synced. A failed sync leaves the commit
outcome uncertain. Tests also covered abrupt exit after an acknowledged
write. Physical power loss was outside this test.

## Java latency

A separate trial ran six warm-up pairs and 240 measured pairs per target.
Each JVM processed 2,048 searches per window.

| Recall@10 | p95 µs | Paired p95 change (95% interval) | p99 µs | Paired p99 change (95% interval) | QPS | Paired QPS change (95% interval) |
|---|---:|---:|---:|---:|---:|---:|
| 95.107% | 48.28 → 43.19 | -10.26% (-11.65 to -9.25%) | 61.35 → 55.93 | -9.35% (-10.60 to -8.49%) | 28,932 → 33,605 | +15.85% (+14.13 to +17.62%) |
| 99.019% | 104.35 → 94.59 | -10.03% (-11.25 to -8.52%) | 123.35 → 112.98 | -8.46% (-10.23 to -6.94%) | 13,363 → 14,966 | +13.50% (+11.65 to +15.50%) |

## Direct exact queries and memory

| Repeated operation | Median µs | Paired time change (95% interval) |
|---|---:|---:|
| Open and close | 14,362.02 → 28.70 | -99.80% (-99.80 to -99.79%) |
| Info | 14,013.26 → 5.54 | -99.96% (-99.96 to -99.96%) |
| Direct exact search | 18,108.38 → 3,970.19 | -77.90% (-79.72 to -77.16%) |
| Pinned exact search | 3,993.19 → 3,752.37 | -5.36% (-7.19 to -2.95%) |
| v0.1.6 pinned single → direct batch, per query | 3,752.37 → 3,395.34 | -9.29% (-13.70 to -5.95%) |

Eight exact readers added 151.38 MiB → 19.13 MiB of resident memory.

The direct API comparison used 16 rounds of 16 warm queries. The last row
compares two modes within v0.1.6. Memory measurements used five fresh
processes per build.

## All SDK trials against v0.1.5

These trials timed each individual query. Python used 96 short pairs per
workload and 12 sustained pairs per target. Java and Node.js each used
48 measured pairs per target after six warm-up pairs. These trials are
independent of the Faiss and extended Java comparisons.

| Client and workload | Recall@10 | Median QPS | Paired QPS change (95% interval) |
|---|---:|---:|
| Python warm | 95.11% | 28,859 → 29,983 | +6.11% (+3.43 to +9.05%) |
| Python warm | 99.02% | 12,957 → 14,216 | +7.55% (+1.97 to +10.20%) |
| Python mixed | 95.11% | 27,616 → 28,880 | +7.36% (+4.39 to +10.17%) |
| Python mixed | 99.02% | 12,316 → 13,472 | +8.81% (+4.87 to +14.27%) |
| Python sustained | 95.11% | 24,551 → 27,523 | +10.82% (+7.31 to +17.08%) |
| Python sustained | 99.02% | 11,625 → 12,901 | +11.34% (+6.32 to +15.38%) |
| Node.js warm | 95.11% | 31,508 → 33,215 | +6.71% (+2.41 to +10.30%) |
| Node.js warm | 99.02% | 13,902 → 15,756 | +9.55% (+5.84 to +14.81%) |
| Java warm | 95.11% | 28,817 → 32,971 | +13.69% (+10.27 to +17.83%) |
| Java warm | 99.02% | 13,078 → 14,783 | +14.38% (+10.87 to +19.37%) |

| Client and workload | Recall@10 | p95 µs | Paired p95 change (95% interval) | p99 µs | Paired p99 change (95% interval) |
|---|---:|---:|---:|---:|---:|
| Python warm | 95.11% | 46.18 → 45.47 | -4.16% (-6.83 to -2.09%) | 54.38 → 53.89 | -2.19% (-4.15 to -0.84%) |
| Python warm | 99.02% | 104.49 → 97.56 | -4.56% (-8.35 to -1.83%) | 119.13 → 112.21 | -4.50% (-7.09 to +0.25%) |
| Python mixed | 95.11% | 48.90 → 46.55 | -5.45% (-7.81 to -2.22%) | 130.05 → 130.72 | -3.22% (-5.27 to -0.78%) |
| Python mixed | 99.02% | 116.33 → 107.53 | -8.97% (-11.90 to -4.21%) | 196.51 → 187.56 | -3.51% (-7.26 to +0.26%) |
| Python sustained | 95.11% | 54.89 → 49.52 | -7.48% (-10.91 to -5.11%) | 144.37 → 134.23 | -4.98% (-6.82 to -2.82%) |
| Python sustained | 99.02% | 128.86 → 115.13 | -8.90% (-11.39 to -6.12%) | 207.19 → 194.80 | -5.10% (-7.98 to +0.78%) |
| Node.js warm | 95.11% | 45.05 → 43.52 | -6.19% (-8.77 to -0.17%) | 58.35 → 54.69 | -6.21% (-7.73 to -3.72%) |
| Node.js warm | 99.02% | 98.78 → 90.73 | -7.37% (-11.02 to -3.09%) | 119.98 → 110.96 | -5.11% (-10.00 to -1.91%) |
| Java warm | 95.11% | 48.59 → 43.39 | -9.96% (-11.98 to -7.55%) | 59.82 → 55.90 | -8.97% (-12.28 to -4.83%) |
| Java warm | 99.02% | 106.09 → 95.70 | -9.66% (-14.31 to -7.48%) | 126.96 → 116.07 | -8.15% (-12.57 to -5.87%) |

## Methods and raw data

Each paired change is the median of within-pair percentage changes.
It can differ from the ratio of the two medians. The 95% intervals use
10,000 paired bootstrap resamples. They describe this host and fixture.
The runner alternated which version went first.

Each scope ran in sequence on CPU 32 of a physical Intel Core i9-10980XE
with private core scheduling (SMT sibling 14), a 2 GiB memory minimum and
limit, and swap disabled. No scope swapped or hit the limit. The separate
endurance pair used CPUs 26 and 27. Storage and memory bandwidth were
shared. Builds used GCC 15.2 Release, Python 3.12.12, Node.js 24.16.0
and OpenJDK 21.0.11 on Linux x64.

[Reproduction guide](../../../docs/paired-soak.md#reproduce-the-v016-comparison-on-linux-x64) ·
[Additional mixed trials](../../../docs/paired-soak.md#isolate-the-hnsw-prefetch-change) ·
[Report generator](../../../tools/clients/report.py)

- [Short trials](mixed.jsonl), [sustained trials](sustained.jsonl), [writes and refresh](batch.json), [resource log](paired.log)
- [Previous build comparison](extended/mixed.jsonl), [resource log](extended/mixed.log)
- [Control](control/recheck.jsonl), [resource log](control/recheck.log), [pilot](bothlinks.jsonl), [resource log](bothlinks.log)
- [Node.js and Java](clients.jsonl), [resource log](clients.log), [extended Java](extended/java.jsonl), [resource log](extended/java.log)
- [Faiss](faiss.jsonl), [exact queries and memory](direct.jsonl), [resource log](extras.log)
