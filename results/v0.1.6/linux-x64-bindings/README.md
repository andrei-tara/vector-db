# Python batch writes and Java search latency in v0.1.6

The [follow-up HNSW comparison](../linux-x64-mixed/README.md) measures the
effect of prefetching on Python searches during concurrent writes.

On December 24, 2026, we repeated the comparison with v0.1.5 (`c54e834`)
and the updated v0.1.6 bindings (`59dc115`). The native SDK binaries for both
versions matched their counterparts in the [original run](../linux-x64/README.md)
byte for byte. The performance changes are confined to the bindings.

The 512-row Python writes took 32.78% less time than v0.1.5. In the
extended Java trial, p95 latency fell 5.79% at 95% recall and 3.01% at
99% recall. Both 95% intervals excluded zero. The 48-pair Java rerun
and the extended run are reported separately below.

## Regression checks

Each comparison uses its own v0.1.5 baseline. Negative time changes favor
v0.1.6. The first column of percentages comes from the original comparison.
The two medians and the paired interval come from the full rerun. The
[preliminary trials](trial/) provide a separate check and are excluded from
the full run statistics.

| Measurement | Original change | Rerun medians, v0.1.5 → v0.1.6 | Paired change (95% interval) | Faster pairs | Pilot change |
|---|---:|---:|---:|---:|---:|
| Python write, 512 rows (ms) | +1.82% | 0.429 → 0.287 | -32.78% (-34.34 to -32.24%) | 47/48 | -34.14% |
| Java p95, 95.107% recall (µs) | +2.17% | 52.72 → 49.52 | -4.85% (-8.47 to -2.20%) | 36/48 | -4.59% |
| Java p95, 99.019% recall (µs) | +1.28% | 115.94 → 114.33 | -1.29% (-4.07 to +1.15%) | 26/48 | -5.08% |

The Python SDK validates the width and format of contiguous float32
memory views, then packs the rows in one operation. Mixed input types,
ordinary lists and strided views still use the general conversion path.
Java binds the single-query function directly with JNA and reuses a
native-order view of the result buffer. Returned hit objects own their
values even after the next search or a reader close.

## Additional Java latency check

The 48-pair interval at 99% recall included zero. We ran 240 fresh
pairs per target on the same isolated CPU to narrow the estimate. Each
build ran 2,048 queries per pair, with six warm-up pairs per setting.
The two JVMs remained open throughout the trial. This table uses only
the additional pairs.

| Recall@10 | p95 µs | Paired p95 change (95% interval) | p99 µs | Paired p99 change (95% interval) | QPS | Paired QPS change (95% interval) |
|---|---:|---:|---:|---:|---:|---:|
| 95.107% | 52.36 → 49.37 | -5.79% (-7.09 to -3.50%) | 65.22 → 61.67 | -5.45% (-6.99 to -3.47%) | 26,403 → 28,062 | +7.94% (+5.61 to +9.15%) |
| 99.019% | 115.82 → 111.58 | -3.01% (-4.93 to -1.83%) | 136.45 → 130.97 | -2.28% (-5.20 to -0.82%) | 11,775 → 12,288 | +3.81% (+2.49 to +5.93%) |

## Search throughput against Faiss

Median queries per second across 30 interleaved rounds per target using the
Python APIs. Batch columns measure individual queries in groups of 32.
Faiss 1.16.1 used one thread with IndexHNSWFlat, M=12 and efConstruction=96.
Both SDK versions used the same reordered HNSW graph with ef 34 and 96.
All engines searched the same 50,000 DEEP vectors of 96 dimensions using
2,048 queries. The Faiss worker tuned efSearch on this query set and
checked that the previous setting missed the target. Results include Python
object construction or NumPy output allocation and exclude index builds.

| Recall target | SDK recall | Faiss recall (ef) | v0.1.5 | v0.1.6 | Faiss | v0.1.6 batch | Faiss batch |
|---|---:|---:|---:|---:|---:|---:|---:|
| 95% | 95.107% | 95.142% (36) | 26,038 | 25,504 | 15,474 | 25,599 | 17,858 |
| 99% | 99.019% | 99.004% (89) | 11,373 | 11,664 | 7,795 | 11,724 | 8,373 |

The v0.1.6 single-query median was 1.65× Faiss at 95% recall and 1.50×
at 99%. Relative to v0.1.5, the paired QPS changes were −0.50% (−5.09%
to +1.54%) and +5.60% (+1.43% to +9.20%). The SDKs returned identical
rankings and distances. The recall figures apply to the tuning queries.

## Durability and refresh

The writer synced once per successful batch and produced identical log
bytes in both versions. The write test timed 48 pairs of 512-row batches.
The Node.js flat test also changes the input representation. The refresh
test timed 16 pairs after adding 100 rows. The local tests checked duplicate
IDs, invalid row widths and values, and recovery after abrupt process exit.

In a separate instrumented macOS build, 32 writes of 512 rows triggered
32 calls to `fsync`. A duplicate batch left the file unchanged and made no
sync call. We then injected an I/O error at the next sync. Python reported
the failure. When we reopened the database, the complete frame was present.
The writer rejected a retry of those IDs and synced the next batch. A sync error leaves
the commit outcome uncertain. These tests do not simulate physical power loss.

| Operation | Median ms | Paired time change (95% interval) |
|---|---:|---:|
| Python rows | 0.429 → 0.287 | -32.78% (-34.34 to -32.24%) |
| Node.js rows | 0.277 → 0.273 | -1.84% (-2.90 to +0.17%) |
| Node.js rows → flat | 0.265 → 0.189 | -19.66% (-29.22 to -15.16%) |
| Reordered refresh | 104.273 → 66.925 | -36.50% (-38.37 to -34.49%) |

## Repeated exact queries and memory

The direct API trial measured 16 rounds of 16 queries on a warm file.
The last row compares single-query and batch modes within v0.1.6.
RSS measures the incremental resident memory of eight simultaneous readers
across five fresh processes per version.

| Repeated operation | Median µs | Paired time change (95% interval) |
|---|---:|---:|
| Open and close | 13,833.41 → 27.08 | -99.80% (-99.81 to -99.79%) |
| Info | 13,937.92 → 5.49 | -99.96% (-99.96 to -99.96%) |
| Direct exact search | 17,816.18 → 3,912.10 | -78.23% (-78.85 to -76.92%) |
| Pinned exact search | 4,053.52 → 3,788.67 | -5.23% (-8.50 to -2.66%) |
| v0.1.6 pinned single → direct batch, per query | 3,788.67 → 3,351.87 | -11.27% (-13.69 to -6.86%) |

Eight exact readers added 151.16 MiB → 19.13 MiB of resident memory.

## SDK searches with and without writes

These independent trials use per-query timers. Compare each client within
a row because runtime overhead and host load vary across trials.
Python used 96 short pairs and 12 sustained pairs of at least five seconds
per setting. During the sustained trials the two workers appended
426,128 and 432,704 rows. Both verified the pinned results,
reopened the committed log, refreshed and met both recall targets.
Node.js and Java used six warm-up pairs and 48 measured pairs at each
setting. All three bindings matched every ranked ID and squared distance
in the initial audits.

All short Python trials passed the existing performance thresholds.
At 99% recall, short windows with concurrent writes showed 2.19% lower
search throughput. The sustained estimate was +3.71%, with an interval
spanning zero. Neither trial measured the maximum ingestion rate.

| Client and workload | Recall@10 | Median QPS | Paired QPS change (95% interval) |
|---|---:|---:|
| Python warm | 95.11% | 24,740 → 25,031 | -0.71% (-1.51 to +1.04%) |
| Python warm | 99.02% | 11,280 → 11,355 | +0.93% (-0.82 to +2.82%) |
| Python mixed | 95.11% | 23,177 → 23,415 | +0.00% (-1.68 to +1.49%) |
| Python mixed | 99.02% | 10,755 → 10,654 | -2.19% (-3.65 to -0.01%) |
| Python sustained | 95.11% | 23,002 → 21,998 | +2.51% (-14.93 to +8.33%) |
| Python sustained | 99.02% | 9,368 → 10,429 | +3.71% (-1.53 to +20.30%) |
| Node.js warm | 95.11% | 26,469 → 25,638 | -2.75% (-6.82 to +0.07%) |
| Node.js warm | 99.02% | 11,465 → 11,563 | +0.22% (-2.65 to +2.76%) |
| Java warm | 95.11% | 25,856 → 27,998 | +6.11% (+3.76 to +11.21%) |
| Java warm | 99.02% | 11,745 → 11,984 | +2.42% (-0.96 to +4.87%) |

| Client and workload | Recall@10 | p95 µs | Paired p95 change (95% interval) | p99 µs | Paired p99 change (95% interval) |
|---|---:|---:|---:|---:|---:|
| Python warm | 95.11% | 53.61 → 52.85 | +0.77% (-0.74 to +2.48%) | 62.10 → 62.30 | +0.75% (-1.12 to +2.22%) |
| Python warm | 99.02% | 118.95 → 119.41 | -0.95% (-2.66 to +1.07%) | 132.12 → 134.10 | +0.28% (-2.92 to +1.26%) |
| Python mixed | 95.11% | 56.55 → 56.14 | +0.14% (-1.27 to +1.56%) | 148.75 → 148.06 | -0.19% (-1.33 to +0.81%) |
| Python mixed | 99.02% | 134.70 → 135.96 | +1.85% (-1.19 to +5.01%) | 214.20 → 217.66 | +0.62% (-0.86 to +2.52%) |
| Python sustained | 95.11% | 58.54 → 59.52 | -3.71% (-6.04 to +17.11%) | 148.69 → 152.70 | -1.97% (-7.63 to +15.61%) |
| Python sustained | 99.02% | 156.36 → 147.74 | -1.91% (-14.45 to +4.53%) | 254.10 → 228.69 | -2.25% (-20.05 to +2.66%) |
| Node.js warm | 95.11% | 51.89 → 53.50 | +1.60% (-0.63 to +6.13%) | 62.63 → 64.61 | +2.50% (-1.18 to +7.77%) |
| Node.js warm | 99.02% | 118.63 → 118.30 | -0.32% (-1.67 to +1.22%) | 137.21 → 136.73 | -1.04% (-3.23 to +0.94%) |
| Java warm | 95.11% | 52.72 → 49.52 | -4.85% (-8.47 to -2.20%) | 64.44 → 61.53 | -3.71% (-7.05 to +1.12%) |
| Java warm | 99.02% | 115.94 → 114.33 | -1.29% (-4.07 to +1.15%) | 136.81 → 133.03 | -2.64% (-6.94 to +0.26%) |

## Reading and reproducing the results

Arrows show separate medians. Changes use the median of ratios within pairs.
These may differ from the ratio of the medians. Intervals come from 10,000
paired bootstrap resamples. They describe this machine and workload.

The Linux x64 host used an Intel Core i9-10980XE, GCC 15.2 Release builds,
Python 3.12.12, Node.js 24.16.0 and OpenJDK 21.0.11. The processes ran
sequentially in scopes with a 2 GiB minimum and limit, swap disabled, and
private core scheduling on CPU 32 (SMT sibling 14). No scope hit its memory
limit or swapped. Storage and memory bandwidth remained shared. The separate
endurance pair used CPUs 26 and 27.

[Reproduction instructions](../../../docs/paired-soak.md#reproduce-the-v016-comparison-on-linux-x64) ·
[Report generator](../../../tools/clients/report.py)

- [Writes and refresh](batch.json), [short trials](mixed.jsonl), [sustained trials](sustained.jsonl), [resource log](paired.log)
- [Node.js and Java](clients.jsonl), [resource log](clients.log)
- [Extended Java trial](extended/java.jsonl), [resource log](extended/java.log)
- [Faiss](faiss.jsonl), [direct queries and memory](direct.jsonl), [resource log](extras.log)
- [Python pilot](trial/batch.json), [Java pilot](trial/java.jsonl), [write resource log](trial/batch.log), [Java resource log](trial/java.log)
