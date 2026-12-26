# v0.1.6 search, memory and durability measurements

See the [follow-up comparison](../linux-x64-bindings/README.md) for results after
the Python and Java binding changes.

On December 24, 2026, we compared the v0.1.6 development build (`eb87f2f`)
with v0.1.5 (`c54e834`) and Faiss 1.16.1 on Linux x86-64. The fixture contains
50,000 DEEP vectors of 96 dimensions and 2,048 queries with exact top-ten IDs.
The two SDKs agreed on all ranked IDs and squared distances at both settings
in Python, Node.js and Java.

## Single queries and batches against Faiss

Median queries per second for 30 interleaved rounds through the Python APIs.
The last two columns count individual queries in batches of 32. Each worker
ran on one thread. Both indexes used HNSW with M=12 and efConstruction=96.
Vector DB used reordered readers at ef 34 and 96. We selected Faiss efSearch
on these queries and confirmed the next lower setting missed each target.
The reported recall applies to this query set. Index build time is excluded.

| Recall target | SDK recall | Faiss recall (ef) | v0.1.5 | v0.1.6 | Faiss | v0.1.6 batch | Faiss batch |
|---|---:|---:|---:|---:|---:|---:|---:|
| 95% | 95.107% | 95.142% (36) | 23,784 | 23,470 | 14,429 | 24,700 | 15,856 |
| 99% | 99.019% | 99.004% (89) | 10,561 | 10,728 | 7,540 | 11,172 | 7,621 |

The ratio of single-query medians favors v0.1.6 over Faiss by 1.63× and
1.42×. Relative to v0.1.5, warm single-query throughput changed little.
The Python APIs return different representations. Vector DB returns hit
objects and Faiss returns NumPy arrays. This comparison includes their costs.

## Default API and shared readers

These are warm Python exact searches, independent of the HNSW trials.
We alternated 16 rounds per build using 16 queries per round. Each timing
is per call or per query. Open and info use an unchanged file after the
initial validation. A cold metadata lookup still checks the complete log.
The last row compares two ways to query v0.1.6, with 16 queries per batch.

| Repeated operation | Median µs | Paired time change (95% interval) |
|---|---:|---:|
| Open and close | 14,600.39 → 29.35 | -99.80% (-99.80 to -99.80%) |
| Info | 14,281.08 → 5.52 | -99.96% (-99.96 to -99.96%) |
| Direct exact search | 19,050.48 → 4,234.78 | -76.95% (-77.83 to -76.54%) |
| Pinned exact search | 4,284.30 → 4,328.77 | +0.66% (-2.53 to +2.77%) |
| v0.1.6 pinned single → direct batch, per query | 4,328.77 → 3,519.04 | -19.12% (-20.23 to -17.79%) |

Eight exact readers added 151.09 MiB → 19.13 MiB of resident memory.
This is the median increase in process RSS over five fresh processes per
version with all eight readers open on the same path. It excludes the
interpreter's starting footprint. Different snapshots can use more memory.

## Synced writes and index refresh

The write tests compared 48 pairs of 512-row batches. The resulting vector
logs were byte-identical. The flat Node.js comparison changes input format
as well as SDK version. The refresh test used 16 pairs after 100 inserts.
The engine can defer derived graph writes while the log stays synced.
Python row writes took 1.82% longer in this run.

| Operation | Median ms | Paired time change (95% interval) |
|---|---:|---:|
| Python rows | 0.400 → 0.409 | +1.82% (+1.12 to +2.78%) |
| Node.js rows | 0.263 → 0.266 | -0.43% (-1.57 to +0.61%) |
| Node.js rows → flat | 0.267 → 0.189 | -18.93% (-29.14 to -13.34%) |
| Reordered refresh | 98.960 → 61.662 | -37.53% (-40.30 to -31.58%) |

## Paired warm sessions and concurrent writes

These are separate trials with per-query latency timers. Compare the builds
within a row. The host was shared and absolute speeds varied between runs.
The Python tests used 96 short pairs per setting and 12 sustained pairs
of at least five seconds per worker. The sustained workers added 440,280
and 440,552 rows respectively. They rechecked the pinned ranking, reopened
the log to count rows and met the recall targets after refresh. Node.js and
Java used 48 pairs per setting. All throughput intervals included zero.
Java p95 latency rose 2.17% in the 95% recall trial.

Arrows show independent medians. Percentage changes use the median of ratios
within pairs, so their signs may differ from the change between medians.
Intervals use 10,000 paired bootstrap resamples. They describe these runs
on one host and do not account for multiple comparisons.

| Client and workload | Recall@10 | Median QPS | Paired QPS change (95% interval) |
|---|---:|---:|
| Python warm | 95.11% | 32,494 → 33,235 | +0.35% (-0.81 to +2.03%) |
| Python warm | 99.02% | 14,818 → 14,952 | -0.70% (-4.39 to +4.39%) |
| Python mixed | 95.11% | 31,659 → 31,500 | +0.32% (-0.86 to +2.32%) |
| Python mixed | 99.02% | 14,197 → 14,012 | -0.41% (-6.78 to +3.37%) |
| Python sustained | 95.11% | 30,794 → 30,172 | +0.31% (-3.72 to +1.88%) |
| Python sustained | 99.02% | 13,819 → 13,765 | +0.60% (-3.37 to +2.47%) |
| Node.js warm | 95.11% | 25,393 → 25,457 | -1.10% (-4.04 to +0.90%) |
| Node.js warm | 99.02% | 11,001 → 11,407 | +1.14% (-2.88 to +4.41%) |
| Java warm | 95.11% | 23,977 → 23,741 | -1.43% (-3.66 to +0.61%) |
| Java warm | 99.02% | 10,915 → 10,937 | -1.66% (-4.17 to +2.21%) |

| Client and workload | Recall@10 | p95 µs | Paired p95 change (95% interval) | p99 µs | Paired p99 change (95% interval) |
|---|---:|---:|---:|---:|---:|
| Python warm | 95.11% | 41.33 → 40.78 | -0.78% (-2.32 to +0.72%) | 48.68 → 47.97 | -0.50% (-3.04 to +1.66%) |
| Python warm | 99.02% | 92.92 → 92.10 | -0.30% (-5.31 to +2.91%) | 104.81 → 104.69 | -1.07% (-5.58 to +3.95%) |
| Python mixed | 95.11% | 42.37 → 42.50 | -0.25% (-2.21 to +1.45%) | 115.41 → 116.28 | +0.58% (-0.57 to +1.99%) |
| Python mixed | 99.02% | 100.38 → 102.40 | +1.10% (-4.50 to +7.22%) | 169.91 → 176.72 | +2.03% (-2.85 to +6.07%) |
| Python sustained | 95.11% | 45.11 → 46.58 | -0.60% (-3.21 to +5.69%) | 116.71 → 118.80 | +0.09% (-1.40 to +2.60%) |
| Python sustained | 99.02% | 108.53 → 108.05 | -0.86% (-3.62 to +4.88%) | 180.74 → 181.16 | -0.57% (-3.04 to +4.01%) |
| Node.js warm | 95.11% | 53.10 → 53.29 | +1.14% (-0.64 to +3.51%) | 63.32 → 64.06 | +0.83% (-0.58 to +4.60%) |
| Node.js warm | 99.02% | 122.98 → 118.23 | -0.86% (-3.68 to +3.16%) | 139.28 → 136.52 | -0.51% (-4.39 to +3.17%) |
| Java warm | 95.11% | 55.45 → 55.61 | +2.17% (+0.48 to +3.60%) | 67.15 → 68.01 | +4.48% (-1.08 to +6.14%) |
| Java warm | 99.02% | 122.27 → 122.67 | +1.28% (-0.94 to +4.02%) | 139.64 → 140.77 | +0.41% (-1.92 to +5.99%) |

## Environment and reproduction

The Linux Intel Core i9-10980XE host ran GCC 15.2 release builds, Python
3.12.12, Node.js 24.16.0 and OpenJDK 21.0.11. Each scope pinned its process
tree to CPU 32, with private core scheduling on the 14/32 sibling pair, a
2 GiB memory minimum and maximum, and swap disabled. Peak cgroup memory was
1.53 GiB or less. No scope hit its memory limit or used swap. Other cores,
storage, frequency and memory bandwidth remained shared. The separate
v0.1.4/v0.1.5 endurance workers used CPUs 26 and 27.

Only complete runs are included. An earlier overnight attempt was interrupted
by a host restart. These trials do not establish long-term endurance or
power-loss behavior.

[Reproduction steps](../../../docs/paired-soak.md#reproduce-the-v016-comparison-on-linux-x64) ·
[Report generator](../../../tools/clients/report.py)

- [Faiss](faiss.jsonl), [direct calls and RSS](direct.jsonl), [resource log](extras.log)
- [Writes and refresh](batch.json), [short trials](mixed.jsonl), [sustained trials](sustained.jsonl), [resource log](paired.log)
- [Node.js and Java](clients.jsonl), [resource log](clients.log)
