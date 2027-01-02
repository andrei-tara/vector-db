# Performance roadmap

## v0.1.11 search candidate

With one Python snapshot reader at ef=96 and a concurrent writer syncing
eight rows at a time, [paired sustained search](../results/v0.1.11/linux-x64-sdk/README.md)
improved 2.94% over v0.1.10 and 5.71% over v0.1.9. The test checks both
worker orders and verifies the loaded engine for each worker.

The [DEEP1M and DEEP10M comparison](../results/v0.1.11/linux-x64-live/README.md)
measured queries during live refresh and after all readers adopted the
new generation. At eight readers and 99% recall, paired throughput after
adoption increased 2.73% on 1M and 2.60% on 10M relative to v0.1.10.
Peak worker RSS was within 0.001 GiB of v0.1.10 on both scales. Individual
live write and refresh times varied. The [full results](../results/v0.1.11/linux-x64-live/report.md)
show all reader counts, comparisons with Faiss and follow-up runs. See
the [reproduction steps](refresh-validation.md) and
[guest fault checks](../results/v0.1.11/recovery/README.md).

## v0.1.10 incremental refresh

The [incremental refresh candidate](../results/v0.1.10/linux-x64-live/README.md)
reduced peak worker RSS by 38.35% on DEEP1M and 32.82% on DEEP10M
relative to v0.1.9. Median time to catch up with a racing append fell by
48.61% and 55.08%, respectively. The [full tables](../results/v0.1.10/linux-x64-live/report.md)
include search latency variation, comparisons with Faiss and follow-up
measurements. See the [v0.1.10 reproduction steps](https://github.com/andrei-tara/vector-db/blob/v0.1.10/docs/refresh-validation.md)
and [guest recovery checks](../results/v0.1.10/recovery/README.md).

## v0.1.9 live refresh

In the [live comparison](../results/v0.1.9/linux-x64-live/README.md),
median write latency during incremental refresh fell from 917 ms to
86 ms on 1M and from 14.48 s to 740 ms on 10M. The new reader
generation matched the ranked IDs of v0.1.8. The [full results](../results/v0.1.9/linux-x64-live/report.md)
separate searches during refresh from fixed-work rounds after adoption.
Large updates and cold starts can still require index maintenance.

## v0.1.9 mixed workload baseline

The [1M and 10M comparison](../results/v0.1.9/linux-x64-mixed/README.md)
tests 1, 4 and 8 readers at 95% and 99% recall with a synced writer.
The candidate and v0.1.8 have identical engine binaries. At 10M, the
first lookup after refreshing one additional row took 13.37 seconds at
2,048 cumulative additions and 29.39 seconds at 2,049. Each boundary
was sampled once. See [how to replay the baseline](mixed-validation.md)
and the [live refresh follow-up](../results/v0.1.9/linux-x64-live/README.md)
for a comparison with concurrent queries and a racing writer.

## v0.1.8 search optimization

In the [Linux x86-64 comparison](../results/v0.1.8/linux-x64-search/README.md), eight Python readers
on 1M DEEP vectors at 99.39% recall achieved 12,847 queries/s. Relative
to v0.1.7, paired throughput improved 35.69%, p95 fell 25.45% and p99 fell
22.80%. At 10M and 99.49% recall the corresponding changes were +38.63%,
−28.64% and −28.22%. Both builds returned identical ranked IDs at the same
search breadth. See the [full tables and uncertainty intervals](../results/v0.1.8/linux-x64-search/report.md)
and [reproduction steps](scale-validation.md#reproduce-the-optimized-search-comparison).

## v0.1.8 development baseline

The [scale and recovery tests](../results/v0.1.8/linux-x64/README.md)
compare the unchanged engine with v0.1.7 and Faiss at 95% and 99% recall@10
on 1M and 10M DEEP vectors. The [tables](../results/v0.1.8/linux-x64/report.md)
show throughput and tail latency with one, four and eight Python readers.
The fault tests cover disk exhaustion and abrupt guest power loss on ext4.
See the [reproduction steps](scale-validation.md).

## v0.1.7 isolated Linux comparison

The [comparison against v0.1.6 and Faiss](../results/v0.1.7/linux-x64/README.md)
includes original and held-out queries, 240-pair write and latency controls,
concurrent writes and refreshed near neighbors. Mixed Python QPS changed
+0.31% and +2.49% at the two recall targets. The first interval includes zero.
Both builds also passed the [12-hour recovery checks](../results/v0.1.7/linux-x64/README.md#endurance).
See the [reproduction procedure](paired-soak.md#reproduce-the-v017-comparison-on-linux-x64).


[Read sessions](usage.md#repeated-queries-in-a-read-session) keep a validated
snapshot and its graph open across queries. A fresh HNSW process can reuse
the persisted graph after validating the database log. The measurements below
separate process startup from query latency.

## v0.1.6 isolated Linux comparison

The [endurance comparison against published v0.1.4](../results/v0.1.6/linux-x64-endurance/README.md)
ran separately from these timed development trials.

The [follow-up run](../results/v0.1.6/linux-x64-mixed/README.md) compares
v0.1.6 (`90acbbd`) with v0.1.5 and Faiss 1.16.1 on 50,000 DEEP vectors.
While the HNSW reader scores one row, it prefetches the graph links and
metadata for the next likely row. A closer match can still take priority.

Against v0.1.5, mixed Python search throughput improved 7.36% at 95%
recall and 8.81% at 99% recall in 96 short pairs. In 12 sustained pairs
per target, it rose 10.82% and 11.34%, respectively. At 99% recall both
writers completed about 455 synced batches per second in the short trials.
A separate batch test showed a 30.75% reduction in time to write 512 rows.

Single-query throughput without writes was 1.71× Faiss at 95% recall
and 1.63× at 99%. In the 240-pair Java run, p95 fell 10.26% and 10.03%
against v0.1.5. Repeated Python direct exact searches were 4.56× faster.
Eight exact readers used 87.4% less incremental resident memory and
reordered refresh took 33.11% less time after 100 inserts.

[Reproduction guide](paired-soak.md#reproduce-the-v016-comparison-on-linux-x64) ·
[Previous binding results](../results/v0.1.6/linux-x64-bindings/README.md) ·
[Original comparison](../results/v0.1.6/linux-x64/README.md)

## v0.1.5 isolated Linux comparison

On December 21, 2026, the development build improved median search throughput
at both recall settings against v0.1.4 (`575da59`) on Linux x86-64. Each SDK returned
identical ranked IDs and distances on 2,048 queries over 50,000 DEEP vectors.
We kept ef at 34 and 96 and measured recall@10 of 95.107% and 99.019%.

| Workload | QPS change at 95.11% | QPS change at 99.02% |
|---|---:|---:|
| Python warm | +9.32% | +7.04% |
| Python with writes | +8.54% | +11.89% |
| Python sustained with writes | +11.99% | +11.16% |
| Node.js warm | +11.80% | +8.64% |
| Java warm | +9.59% | +9.66% |

Python batch time fell **27.67%** and Node.js batch time fell **14.31%**
for the same row inputs. Both builds synced each batch of 512 vectors once
and produced byte-identical logs. Reordered refresh after 100 additions
took 8.77% less time. All paired throughput intervals were positive.
Python p99 latency with concurrent writes at 95.11% recall was essentially
unchanged in short trials (−0.20%, interval −1.97% to +1.03%).

The two runs used CPU 27 with private core scheduling, a 2 GiB cgroup
minimum and limit and no swap. The rest of the host and storage were shared.
These results cover one x86-64 CPU and 96-dimensional vectors. The sustained
windows lasted at least five seconds each. Both builds later completed a separate
[12-hour endurance comparison](../results/v0.1.5/linux-x64/endurance/README.md).
Physical power interruption remains untested.

[Full paired results, tail latencies and raw samples](../results/v0.1.5/linux-x64/README.md) ·
[Reproduction guide](paired-soak.md#reproduce-the-v015-comparison-on-linux-x64)

## v0.1.4 isolated Linux comparison

On December 19, 2026, we compared the v0.1.3 source (`f1c9cf1`) with
v0.1.4 development commit `723edae` on Linux x86-64. **Batch writes took less time
in all three input formats.** Search returned the same ranked top ten IDs
and distances on 2,048 queries over 50,000 DEEP vectors. All six throughput
intervals include zero, so the run cannot rule out small gains or losses.

Both Linux release builds used CPU 27 with a private core scheduling group,
a 2 GiB cgroup minimum and limit, and swap disabled. The endurance workers
ran on separate physical cores. Storage and the host were shared. Peak
cgroup memory was 702 MiB with no OOM kills. The kernel did not report
a throttling counter for this scope.

| Operation | Baseline ms | Candidate ms | Paired time change |
|---|---:|---:|---:|
| Python float32 rows | 2.510 | 0.527 | -79.14% |
| Node typed rows | 0.414 | 0.301 | -28.39% |
| Node typed rows vs flat | 0.422 | 0.211 | -49.11% |
| Reordered refresh | 114.521 | 112.605 | -1.81% |

We measured 48 pairs of 512 × 96 rows with one sync per batch, and 16 pairs of reordered refreshes after 100 appends. For each write test the two builds produced byte-identical logs.

| Window | Recall | QPS old → new | Paired QPS change (95% interval) | p95 µs old → new | p99 µs old → new |
|---|---:|---:|---:|---:|---:|
| warm | 95.11% | 23,858 → 22,973 | -0.52% (-3.92 to +2.98%) | 56.69 → 57.93 | 67.26 → 69.10 |
| warm | 99.02% | 10,746 → 10,695 | -2.11% (-4.16 to +0.82%) | 127.43 → 128.91 | 145.84 → 147.90 |
| mixed | 95.11% | 21,605 → 21,297 | +1.86% (-1.85 to +5.27%) | 62.65 → 63.01 | 144.96 → 146.51 |
| mixed | 99.02% | 9,833 → 9,728 | -1.62% (-3.15 to +3.43%) | 161.86 → 164.84 | 220.17 → 221.11 |
| sustained | 95.11% | 21,180 → 20,552 | -1.73% (-8.64 to +1.18%) | 64.22 → 68.00 | 145.40 → 149.67 |
| sustained | 99.02% | 9,209 → 9,082 | -0.15% (-1.94 to +4.93%) | 176.27 → 177.80 | 233.71 → 232.53 |

Each warm and mixed trial used 48 alternating pairs of 2,048 searches at
each setting (ef 34 and 96). Sustained mixed trials used six pairs lasting
at least four seconds per window, so those estimates are less precise.
A concurrent writer synced eight rows at a time and paused for 2 ms between
batches in mixed trials. [The Python benchmark](../tools/bench_mixed.py) times searches against a fixed 50,000-row snapshot. The writer adds synthetic rows far from the queries. Readers refresh only after timing ends and meet the recall targets against the original reference IDs. These trials do not measure refresh pauses, visibility of nearby inserts or long-running service latency.
The tables show separate medians per build. Paired changes use the median
of within-pair ratios, which can differ in direction from the ratio of the
medians. Intervals use 10,000 percentile bootstrap resamples of pairs.

[Write and refresh times](../results/v0.1.4/linux-x64/batch.json) ·
[Warm and mixed trials](../results/v0.1.4/linux-x64/mixed.jsonl) ·
[Sustained trials](../results/v0.1.4/linux-x64/sustained.jsonl) ·
[Reproduction guide](paired-soak.md)

### Automated performance checks

On pull requests, manual dispatch, and pushes to `main`, `perf/**` and `packaging/**`,
[Paired performance](../.github/workflows/performance.yml) builds the candidate
and three pinned releases on one Ubuntu runner. The v0.1.9 and v0.1.8 comparisons
use [70,000 rows and ef 394](../tools/bench_wide.py), crossing the 65,536-row
visit-table threshold and the 256-entry local shortlist limit. It checks
matching top-ten IDs and at least 99% recall against exact search for 1,536
queries. After two warm-up pairs, 12 pairs alternate which build runs first.
The throughput and tail latency thresholds below apply to those paired results.

Each comparison against v0.1.9, v0.1.8 and v0.1.6 includes 48 batches per
format and 16 pairs for both the initial refresh and one-row catch-up.
Each also runs 16 short Python warm and mixed pairs, 12 sustained mixed
pairs and 16 Java pairs per setting. The `--refresh-ci` checker compares
the writer rate in both short and sustained runs. Use `--ci` to replay
the older four-pair sustained runs. The workflow uses a seeded 50,000-row
synthetic fixture with eight coordinates repeated to 96 dimensions. Recall can approach 100% at both
settings. Use DEEP and isolated hardware to evaluate small changes at the
measured recall points above.

The job requires matching write logs, identical initial search rankings and
distances, and recall@10 of at least 95% and 99% before and after refresh.
It rejects missing rounds, invalid timings, incomplete query passes and missing concurrent writes. It also compares the writer batch rate, sustained mixed windows and Java tail latency. To limit false alarms on a
shared runner, a timing failure requires at least 75% of pairs to slow down
and a median paired change beyond the corresponding limit.

| Metric | Failure threshold |
|---|---:|
| Search throughput or synced writer batch rate | More than 10% lower |
| Batch time, refresh, catch-up or p95 search latency | More than 15% higher |
| p99 search latency | More than 25% higher |

For a controlled release run, `python tools/check_performance.py RESULTS 96 --release`
also checks the 240 Java pairs per target, the sustained sample counts, elapsed
times and write activity. It requires 240 Node pairs per target and 240 equal-input
write pairs per format. Reserve `--historical` for replaying older results without
these controls. A median throughput loss over 2% or time increase over
5% fails when a two-sided sign test on non-tied pairs gives `p < 0.05`.
Otherwise a change beyond the margin is flagged for review. These per-metric
screens complement the paired intervals. A passing gate alone cannot establish
equivalence. The Faiss comparison is reported separately.

The Actions summary lists changes and counts of slower pairs. To replay
the timing checks on the stored short trials, run
`python tools/check_performance.py results/v0.1.4/linux-x64 48` from the repo root.
The short-trial command omits sustained trials. The endurance supervisor checks the long runs separately.

## v0.1.4 shared Apple Silicon comparison

On December 19, 2026, we tested release builds of the pinned v0.1.3 source
(`f1c9cf1`) and the development branch on the same shared Apple Silicon Mac.
The machine was under variable load. These numbers describe that run only.
They cannot establish a speedup or exclude a small regression. The Linux
endurance campaign was separate.

Both versions produced identical top-ten IDs and distances on 2,048 DEEP
queries against the same 50,000 rows. The Python search benchmark uses a
reordered snapshot while an independent writer adds eight distant vectors
per batch, syncs and waits two milliseconds. It checks the final log count
and verifies both recall thresholds again after refreshing the readers.
Each pair alternates which build runs first.

| Recall@10 | Trial | QPS v0.1.3 → candidate | Paired QPS change | p95 µs v0.1.3 → candidate | p99 µs v0.1.3 → candidate |
| --- | --- | ---: | ---: | ---: | ---: |
| 95.11% | Warm | 28,519 → 27,212 | +0.11% | 65.12 → 69.79 | 110.50 → 109.17 |
| 99.02% | Warm | 11,959 → 12,381 | −2.00% | 150.40 → 164.60 | 286.73 → 257.29 |
| 95.11% | Short mixed | 22,096 → 27,547 | +11.81% | 80.04 → 73.44 | 175.52 → 131.10 |
| 99.02% | Short mixed | 11,942 → 12,034 | −2.25% | 155.75 → 151.48 | 291.27 → 267.92 |
| 95.11% | Sustained mixed | 28,615 → 32,510 | +13.41% | 68.08 → 60.69 | 129.02 → 104.73 |
| 99.02% | Sustained mixed | 15,755 → 15,317 | +0.28% | 122.58 → 125.38 | 185.77 → 191.27 |

Warm and short mixed trials use 48 paired windows per setting, each with
2,048 searches. Sustained trials use six pairs of windows lasting at least
four seconds per setting. Values are medians of window measurements. The
paired column takes the median of the individual ratios, so its direction
can differ from that of the separate medians. The isolated Linux run above repeats the sustained 99% test.

| Median operation time | v0.1.3 | Candidate |
| --- | ---: | ---: |
| Python contiguous float32 views | 2.495 ms | 0.854 ms |
| Node.js typed rows | 0.638 ms | 0.481 ms |
| Node.js typed rows vs flat input | 0.532 ms | 0.372 ms |
| Reordered refresh after 100 appends | 104.54 ms | 95.38 ms |

Each write sample includes one durable batch of 512 × 96 components.
Both builds produced identical files. There were 48 pairs for each write
test and 16 refresh pairs, after four warmups. A reordered refresh now
records the previous graph boundary during the validated read of the new
snapshot. A matching canonical graph can be extended without rereading the
entire log a second time for prefix validation. A different boundary still
uses full verification. The reordered layout is still regenerated.

[Reproduction guide](paired-soak.md) · [Short trials](../results/v0.1.4/mixed.jsonl)
· [Longer trials](../results/v0.1.4/sustained.jsonl)
· [Write and refresh pairs in milliseconds](../results/v0.1.4/batch.json)

## P1 batch writes and refresh memory

On 18 December 2026 we compared the development build with v0.1.2 on the
same 50,000-row DEEP workload described below. Both builds used the Python
extension on the same shared Linux host, pinned to CPU 25 with private
core scheduling, 2 GiB cgroup protection and limit, and swap disabled.
The files were on ext4 on NVMe. No throttling, major faults or swap were
recorded. Writes and search were timed separately.

| Median across four trials per build | v0.1.2 | Development |
| --- | ---: | ---: |
| 100 individually synced calls, writes/s | 150.5 | 151.5 |
| 100 rows with a reordered reader, writes/s | 149.9 individual | 3,653.7 grouped |
| Exact refresh after 100 rows | 36.52 ms | 3.99 ms |
| Original-order HNSW refresh after 100 rows | 102.74 ms | 72.91 ms |
| Reordered HNSW refresh after 100 rows | 141.10 ms | 133.32 ms |
| Reordered HNSW refresh with no new rows | 10.59 ms | 3.18 ms |
| Peak process RSS with a reordered reader | 81.65 MiB | 50.28 MiB |
| Two writers on independent files, combined individual writes/s | 151.0 | 152.7 |

The grouped case uses one [batch call](sdk.md#durable-batch-writes) and one
sync for all 100 rows. Acknowledgment comes after that sync. v0.1.2 issued
100 separate calls with 100 syncs. Both produced identical logs. This speedup
requires batching. Two writers on the same drive saw little throughput gain
even on separate databases. The refresh and RSS trials used fresh worker
processes, one append group and five additional unchanged refreshes each.
RSS includes the Python process and mapped pages.

| Measured recall@10 | v0.1.2 median QPS | P1 median QPS | Median paired change | 95% bootstrap interval | Paired change in p95 latency |
| --- | ---: | ---: | ---: | ---: | ---: |
| 95.11% | 37,609 | 37,712 | +0.54% | +0.16% to +0.85% | −0.45% |
| 99.02% | 17,606 | 17,580 | +0.03% | −0.24% to +0.38% | −0.08% |

We retained 384 pairs per target, alternating build order and using the same
2,048 held-out queries and 10,000 bootstrap resamples as the v0.1.2 study.
The ordered IDs and distances matched exactly. These warm search trials
cannot rule out a small slowdown at 99% recall. They do not establish
performance under sustained concurrent writes or on Windows.

The paired change is the median of within-pair percentage differences. At
99% recall this is slightly positive even though the separate QPS medians
go in the opposite direction. The [individual write trials](../results/p1/refresh.csv),
[batch and memory trials](../results/p1/extra.csv) and [search pairs](../results/p1/paired.csv)
use `old` for v0.1.2 and `new` for P1. Search latency columns are in
microseconds. In the parallel case only combined throughput was timed.

The separate [24-hour reliability exercise](../tools/soak_writes.py)
uses two writers, periodic reopen and refresh checks, and synthetic inserts
far from the query set. Its results are excluded from these measurements.

## Durable vector writes and refresh

For repeated inserts, reuse one [SDK database instance](sdk.md#create-and-query-a-database-in-python).
The first write validates the log and builds a hash table of IDs. Later writes
reuse that table while the file stays unchanged between calls. Each successful
append still takes the file lock and syncs its record. On refresh, a verified
graph prefix lets HNSW insert only the new rows. Validation, layout reordering
and saving the updated graph still involve the full snapshot.

On 18 December 2026 we compared [the baseline](https://github.com/andrei-tara/vector-db/commit/0024a5b)
with [the optimized writer](https://github.com/andrei-tara/vector-db/commit/a1a32a7)
using Python's CPython extension and 50,000 96-dimensional DEEP vectors.
Each trial started with fresh copies of the database, graph and reordered
layout. We added 100 distinct IDs with the same vector, then refreshed an
open reader. The table reports medians across four trials per build with
alternating run order.

| Operation | Baseline | Optimized |
| --- | ---: | ---: |
| Throughput including first write | 38.7 writes/s | 151.5 writes/s |
| First write | 41.28 ms | 31.73 ms |
| Median write latency for calls 2–100 | 25.49 ms | 6.34 ms |
| Reordered reader refresh after 100 writes | 12.64 s | 149.55 ms |

Throughput increased **3.92×** and refresh was **84.5× faster**. Readers
kept the original 50,000 rows until refresh and saw 50,100 afterward. Every
incrementally updated graph matched the full rebuild byte for byte. Storage
sync cost affects throughput. These figures cover a single writer on a local
NVMe drive. They do not measure concurrent writers or document upserts.
The v0.1.2 Windows writer also [checks the log fingerprint](architecture.md#storage-and-recovery)
on reuse, so the Linux timings do not predict Windows throughput.
[Download the eight write trials](../results/deep96-write-trials.csv).

### Search after the write path changes

We measured warm `search()` separately on the original 50,000 rows. Both
builds returned identical ordered IDs and distances for 2,048 held-out queries.
Recall@10 uses exhaustive float64 rankings. Each timed block followed 128
warmup calls and included per-query timing and Python result construction.

| Recall@10 | ef | Baseline QPS | Optimized QPS | Paired change (95% interval) | Median round p95 latency, before → after |
| --- | ---: | ---: | ---: | ---: | ---: |
| 95.11% | 34 | 31,196 | 31,722 | +0.13% (−0.74% to +1.07%) | 44.24 → 43.42 µs |
| 99.02% | 96 | 14,323 | 14,368 | +1.38% (−1.36% to +2.85%) | 98.55 → 98.39 µs |

We found **no statistically significant throughput change** at either target.
Both intervals allow small regressions. Each target had 384 alternating
pairs across two series of 96 and 288 pairs. QPS columns show each build's
median. Paired change is the median of the within-pair percentage changes.
Intervals use 10,000 bootstrap resamples of pairs. We retained every measured
pair. The [round data](../results/deep96-write-search.csv) use `old` for the
baseline and `new` for the optimized build. The earlier SDK comparison below
uses a different query set and timing protocol.

Both builds used GCC 15.2, CMake Release and Python 3.12.12 on a shared
Intel Core i9-10980XE Linux host with ext4 on NVMe. We ran writes and searches
sequentially, pinned workers to CPU 25 and used a private Linux core scheduling
group for its SMT sibling. Each cgroup requested 2 GiB memory protection, a
2 GiB limit and zero swap. The runs recorded no major page faults, swap or
CPU throttling. Shared disk and memory bandwidth can still affect timing.

## SDK search on 50,000 DEEP vectors

On 17 December 2026, we measured single-query searches over 50,000
96-dimensional float32 vectors using 128 held-out queries. All three SDKs
used the same reordered HNSW graph in warm read sessions. Python called
the public `search()` method through the CPython extension, including result
object construction. These numbers exclude startup, embedding and index
construction. The [DEEP10M comparison](#five-engine-deep10m-comparison)
uses a different corpus size and measures the engines separately.

### Elapsed time per search

Each cell reports the median of 192 round p95 estimates at the indicated
recall@10. Lower is better. A win means a strictly lower p95 than Faiss
in the same round.

| Client | 95% recall | Wins vs Faiss | 99% recall | Wins vs Faiss |
| --- | ---: | ---: | ---: | ---: |
| Python AVX-512 | 30.160 µs | 188/192 | 62.530 µs | 191/192 |
| Node.js AVX-512 | 28.940 µs | 191/192 | 59.090 µs | 192/192 |
| Java AVX-512 | 30.470 µs | 187/192 | 60.795 µs | 191/192 |
| Python AVX2 | 32.300 µs | 182/192 | 67.670 µs | 177/192 |
| Prior Python AVX-512 | 32.480 µs | 175/192 | 67.230 µs | 176/192 |
| Faiss | 41.370 µs | — | 84.915 µs | — |
| hnswlib | 42.520 µs | 87/192 | 109.580 µs | 25/192 |

### Thread CPU time per search

The CPU timer includes the elapsed clock reads, so CPU measurements can
slightly exceed elapsed measurements. Compare clients within one table.

| Client | 95% recall | Wins vs Faiss | 99% recall | Wins vs Faiss |
| --- | ---: | ---: | ---: | ---: |
| Python AVX-512 | 30.690 µs | 190/192 | 63.030 µs | 191/192 |
| Node.js AVX-512 | 29.440 µs | 191/192 | 59.420 µs | 192/192 |
| Java AVX-512 | 30.835 µs | 187/192 | 61.180 µs | 191/192 |
| Python AVX2 | 32.780 µs | 181/192 | 68.170 µs | 178/192 |
| Prior Python AVX-512 | 33.030 µs | 175/192 | 67.825 µs | 176/192 |
| Faiss | 41.975 µs | — | 85.120 µs | — |
| hnswlib | 43.015 µs | 87/192 | 110.275 µs | 27/192 |

The updated Python path reduced median CPU p95 by **6.38% and 7.54%**
against AVX2 at 95% and 99% recall respectively. It beat AVX2 in 153 and
165 paired rounds. Against the previous AVX-512 loop, the reductions were
7.08% and 7.07%. The previous loop reloaded the query for every neighbor.
The [updated scorer](architecture.md#hnsw-distance-scoring) reuses it.
All four tested builds (including the portable fallback) returned identical
IDs and distances across 2,952 checks.

### Measurement conditions

- **Hardware.** Shared Linux x86-64 server, Intel Core i9-10980XE. Workers
  ran on logical CPU 25 with private core scheduling on its SMT pair.
  The memory limit was 2 GiB with swap disabled. Peak use was 376 MiB.
  Other workloads could still affect scheduling, cache and memory bandwidth.
- **Software.** Python 3.12.16, Node.js 24.16.0, OpenJDK 21.0.11,
  faiss-cpu 1.13.2 with AVX-512 and hnswlib 0.8.0. The current SDKs
  selected AVX-512 automatically. The AVX2 test build disabled AVX-512
  dispatch. The prior Python build used the previous AVX-512 scorer.
- **Timing.** Two 96-round series rotated and reversed client order.
  At each search breadth, we took the median of five pass p95s across
  128 queries and interpolated linearly between measured recall points.
  We checked recall outside the timed searches.
- **Retries.** We repeated 117 of 309 attempts due to resource checks
  including major faults, CPU utilization below 98% or full CPU stalls
  above 0.5%. No latency cutoff applied. Including retries, Python still
  had 4.36% and 10.12% lower median CPU p95 than AVX2 at the two targets.

[Download the accepted round estimates](../results/deep96-sdk-rounds.csv).
Group by clock and recall, then take the median of each client column
across both series. The `baseline` column is the prior Python AVX-512 build.

## CLI baseline

Before graph persistence, a release build on an Apple M4 with macOS arm64 and Apple Clang 21 measured
the following wall-clock times on 25,000 GloVe vectors. This is the process
boundary that a CLI user or the current Python adapter pays.

| Operation | Median | Range across five passes |
| --- | ---: | ---: |
| Open and validate the store via `info` | 31.6 ms | 29.4–36.5 ms |
| One exact query | 32.1 ms | 28.7–36.1 ms |
| 128 exact queries in one process | 53.5 ms | 49.5–65.0 ms |
| One HNSW query, including graph build | 1.60 s | 1.29–1.73 s |
| 128 HNSW queries in one process, including one graph build | 1.47 s | 1.31–1.69 s |

The two HNSW ranges overlap. Their similar totals show how strongly graph
construction dominates this workload. The exact-search median is close to
the `info` median, which points to process startup and checked file loading
as the main costs of a single exact query.

The store fixture uses the same GloVe corpus and held-out queries as the
[engine comparison](../results/engine-comparison.md). The harness writes the
fixture outside the clock, runs one warmup per operation, then rotates five
timed passes across the operations. Every sample launches a new process
on an already-accessed file. Search includes all reads, graph construction
when applicable, and output serialization. Batch totals cover 128 queries.
The totals represent time to finish the batch.

```sh
python3 tools/measure_cli.py build/datasets/glove25-25000-fresh-holdout.vdbemb \
  --binary build/graph-cache-before/build/vector-db
```

Build the earlier executable using the [startup benchmark commands](#hnsw-cache-startup-benchmark).
Prepare the input using the [GloVe reproduction steps](../results/engine-comparison.md#reproduce).
See [all CLI timing samples](../results/glove25-cli-baseline.json) and the
[measurement source](../tools/measure_cli.py).

## Persistent read-session benchmark

Before graph persistence, a release build on an Apple M4 with macOS arm64 and Apple Clang 21 compared
three Python paths on the same 25,000 GloVe vectors. Each pass used 24
held-out queries, with three timed passes and identical query order within
each pass. HNSW used `ef=64` and reached 98.33% recall@10 against exact
search on these queries. The benchmark compared the returned IDs and
distances across all three paths for every query.

| Search | Fresh process p50 / p95 | Open session p50 / p95 | Warm p50 speedup |
| --- | ---: | ---: | ---: |
| Exact | 29.93 / 35.27 ms | 0.242 / 0.595 ms | 124× |
| HNSW | 1,441.73 / 2,264.72 ms | 0.233 / 0.461 ms | 6,176× |

| Search | Session startup median | 24 separate calls | 24 calls in a session, including startup | One batch of 24 | Session total speedup |
| --- | ---: | ---: | ---: | ---: | ---: |
| Exact | 31.47 ms | 717.72 ms | 38.21 ms | 35.69 ms | 18.8× |
| HNSW | 1.57 s | 36.79 s | 1.58 s | 1.59 s | 23.3× |

The fresh measurements call `VectorDB.search` once per query. Session
per-query latencies begin after the worker reports ready and include the
Python call, pipe exchange, and response parsing. The total includes opening
the session. A first HNSW response in that build took about 1.57 s. `search_many` also
amortizes startup when all queries are available at once. The session supports
the same reuse for queries that arrive over time.

After [preparing the GloVe holdout](../results/engine-comparison.md#reproduce),
build the earlier executable as shown in the [startup benchmark](#hnsw-cache-startup-benchmark) and run from the repository root.

```sh
python3 -m tools.measure_read_session build/datasets/glove25-25000-fresh-holdout.vdbemb \
  --binary build/graph-cache-before/build/vector-db
```

[Raw latency samples and environment](../results/glove25-read-session.json) ·
[Benchmark source](../tools/measure_read_session.py)

## HNSW cache startup benchmark

This comparison used the same 25,000 GloVe vectors, `ef=64`, and two Apple
Clang 21 release builds on an Apple M4. Every sample started a new Python
read session with warm filesystem caches. It timed from opening the session
to the ready response and then to the first query result. Seven timed passes
followed an untimed warmup. The older executable was built from `2825d40`.

| Path | Median startup | Median first response |
| --- | ---: | ---: |
| Before graph persistence | 1,208.85 ms | 1,209.01 ms |
| Cache miss, including rebuild and save | 1,223.59 ms | 1,223.76 ms |
| Cache hit, including log and cache validation | 35.99 ms | 36.20 ms |

A cache hit made median startup **33.6× faster**. The sidecar occupied
1.96 MiB. Four held-out queries returned identical IDs and distances in
all three paths on every pass. In this earlier benchmark, before
[incremental graph updates](#durable-vector-writes-and-refresh),
after appending a 25,001st vector the first
reopen took 1,218.71 ms and returned that vector as the nearest hit. A
subsequent open reported a cache hit.

After [preparing the GloVe holdout](../results/engine-comparison.md#reproduce),
run from the repository root.

```sh
git worktree add --detach build/graph-cache-before 2825d40
make -C build/graph-cache-before
make
python3 -m tools.measure_graph_cache build/datasets/glove25-25000-fresh-holdout.vdbemb \
  --baseline-binary build/graph-cache-before/build/vector-db
```

[Raw timings](../results/glove25-graph-cache.json) ·
[Benchmark source](../tools/measure_graph_cache.py)

## Log loading on a graph-cache hit

On an Apple M4, two Apple Clang 21 builds at `-O3` reopened the same 25,000
GloVe vectors using a graph cache created by the earlier build (`6a27d08`).
The fixture's files were warm in the operating system. Across 21 paired
passes, both builds returned the same IDs and distances on four held-out
queries. They reused the same graph cache file.

| Operation | Before, p50 / p95 | After, p50 / p95 | Median speedup |
| --- | ---: | ---: | ---: |
| `info` with log validation | 29.39 / 30.53 ms | 4.35 / 5.50 ms | 6.76× |
| HNSW cache-hit startup | 36.13 / 36.72 ms | 12.02 / 13.55 ms | 3.01× |
| HNSW first response | 36.52 / 37.03 ms | 12.28 / 13.89 ms | 2.97× |

A separate instrumented build recorded nine openings per version with a
monotonic timer around individual load phases. The table reports their
medians. These timings include timer overhead and exclude the file header,
process startup, and graph decoding.

| Log loading phase | Before | After |
| --- | ---: | ---: |
| Frame-read calls | 25,000 | 45 |
| Time in frame reads | 7.82 ms | 0.23 ms |
| Frame checksum validation | 18.63 ms | 0.98 ms |
| Snapshot fingerprint | 2.16 ms | 3.03 ms |
| Record decoding | 0.90 ms | 0.89 ms |

The loader now reads consecutive complete frames in blocks of up to 64 KiB.
A table-driven slicing-by-eight implementation calculates the same IEEE CRC-32
on each frame. Validation still rejects a complete frame with a bad checksum
and ignores an incomplete tail. The log and graph-cache formats are
compatible across both builds.

After [preparing the GloVe holdout](../results/engine-comparison.md#reproduce),
run the benchmark from the repository root.

```sh
git worktree add --detach build/log-loading-before 6a27d08
git worktree add --detach build/log-loading-after 3614d53
make -C build/log-loading-before
make -C build/log-loading-after
python3 -m tools.measure_log_loading build/datasets/glove25-25000-fresh-holdout.vdbemb \
  --baseline-binary build/log-loading-before/build/vector-db \
  --binary build/log-loading-after/build/vector-db
```

[Raw benchmark and profiling samples](../results/glove25-log-loading.json) ·
[Benchmark source](../tools/measure_log_loading.py)

## Cache-hit startup on 100000 NYTimes vectors

This run used 100,000 normalized 256-dimensional NYTimes vectors, four times
as many vectors and over ten times as many dimensions as the GloVe-25 run.
The seeded sample skips zero rows and selects disjoint query vectors.
[ANN-Benchmarks dataset table](https://github.com/erikbern/ann-benchmarks#data-sets)

Phase timers in a separate build measured nine cache-hit reopens per version
on an Apple M4. The baseline was commit `3614d53`.

| Instrumented phase, median | Before | After |
| --- | ---: | ---: |
| Log fingerprint | 182.84 ms | 19.66 ms |
| Graph loading and validation | 34.74 ms | 39.55 ms |
| Log reads | 10.65 ms | 12.39 ms |
| Record checksums and decoding | 87.02 ms | 95.74 ms |

Fingerprinting took 5.26× as long as graph loading in the baseline. The
engine now uses streaming XXH64 for the complete log prefix, with the same
per-frame CRC-32 checks. Both builds produced identical graph edges and
returned the same IDs and distances for the measured queries and an
additional check of 32 held-out queries. [XXH64 specification](https://github.com/Cyan4973/xxHash/blob/dev/doc/xxhash_spec.md#xxh64-algorithm-description)

| Operation | Before, p50 / p95 | After, p50 / p95 | Median speedup |
| --- | ---: | ---: | ---: |
| Cache-hit startup | 350.14 / 400.12 ms | 171.56 / 185.58 ms | 2.04× |
| First HNSW response | 352.30 / 403.36 ms | 173.51 / 187.86 ms | 2.03× |
| `info` with log validation | 115.23 / 132.83 ms | 115.44 / 125.80 ms | 1.00× |

The end-to-end results are from 21 paired runs using Apple Clang 21 at
`-O3`, `ef=64`, fresh processes, warm filesystem caches, and prebuilt
sidecars for each version. A separate upgrade check opened a valid version 1
sidecar and migrated its existing graph in about 0.78 s. Upgrade time is
outside the cache-hit measurements.

```sh
uv run --script tools/prepare_embeddings.py --dataset nytimes256 --download \
  --corpus-count 100000 --calibration-count 32 --evaluation-count 128 --seed 20261217 \
  --expected-input-sha256 6ad5d2cde6d6a6f21528d541901304ebfd40885d6ce6afae37bccbe278254a93
git worktree add --detach build/large-cache-before 3614d53
make -C build/large-cache-before
make
python3 -m tools.measure_log_loading build/datasets/nytimes256-100000.vdbemb \
  --baseline-binary build/large-cache-before/build/vector-db --separate-caches
```

[Raw benchmark and profiling samples](../results/nytimes256-cache-hit.json) ·
[Benchmark source](../tools/measure_log_loading.py)

## CRC-32 and record decoding on wide logs

On the [100,000-vector NYTimes workload](#cache-hit-startup-on-100000-nytimes-vectors),
phase timers separated the record checksum and decode loops on an Apple M4.
Ten alternating cache-hit reopens per build followed a warmup. The phase
times include timer overhead. The baseline was `b244236`.

| Instrumented phase, median | Before | After |
| --- | ---: | ---: |
| Record CRC-32 validation | 38.85 ms | 9.25 ms |
| Record decoding | 15.88 ms | 15.32 ms |

CRC-32 took about 2.4× as long as decoding in the baseline. The optimized
build uses the Arm IEEE CRC-32 instructions when the compiler target exposes
them. Other targets use the existing slicing-by-eight algorithm, and both
paths produce the same on-disk checksum. [Arm CRC-32 intrinsics](https://arm-software.github.io/acle/main/acle.html#crc32-intrinsics)

| Operation | Before, p50 / p95 | After, p50 / p95 | Median speedup |
| --- | ---: | ---: | ---: |
| `info` with log validation | 63.51 / 65.31 ms | 34.81 / 36.50 ms | 1.82× |
| Cache-hit startup | 93.86 / 118.54 ms | 63.98 / 72.34 ms | 1.47× |
| First HNSW response | 95.05 / 121.41 ms | 64.97 / 74.30 ms | 1.46× |

The end-to-end results are from 21 paired runs using Apple Clang 21 at
`-O3` and `ef=64`, with fresh processes and warm filesystem caches. Both
binaries read a byte-identical log and reused the same graph cache. The
benchmark also compared 32 held-out queries and found identical IDs and
distances in both builds.

After [preparing the NYTimes sample](#cache-hit-startup-on-100000-nytimes-vectors),
run from the repository root on an Arm target with CRC-32 support.

```sh
git worktree add --detach build/record-crc-before b244236
make -C build/record-crc-before
make
python3 -m tools.measure_log_loading build/datasets/nytimes256-100000.vdbemb \
  --baseline-binary build/record-crc-before/build/vector-db
```

[Raw profiles and benchmark samples](../results/nytimes256-record-crc.json) ·
[Benchmark source](../tools/measure_log_loading.py)

## Cache-hit startup scaling

Three seeded samples from the NYTimes corpus held vector width at 256
dimensions. Each size used 21 paired fresh-process reopens with warm
filesystem caches, a prebuilt HNSW sidecar shared by both builds, and
`k=10`, `ef=64`. Both builds used Apple Clang 21 at `-O3` on an Apple M4.
The baseline was `6c8f6fa`, which already used Arm CRC-32.

| Vectors | Log + graph (MB) | Ready, before p50 / p95 | Ready, after p50 / p95 | First response p50, before → after |
| ---: | ---: | ---: | ---: | ---: |
| 50,000 | 52.0 + 4.0 | 31.74 / 47.70 ms | 25.93 / 32.05 ms | 32.71 → 26.87 ms |
| 100,000 | 104.0 + 7.9 | 61.35 / 66.27 ms | 49.23 / 51.64 ms | 62.41 → 50.29 ms |
| 200,000 | 208.0 + 15.7 | 120.82 / 136.35 ms | 98.10 / 105.53 ms | 121.89 → 99.36 ms |

The optimized build reduced median startup by 18–20% across the three sizes.
Doubling from 100,000 to 200,000 rows nearly doubled median startup. The
engine still reads and validates the entire log and graph on every reopen.
At each size, both builds reused a byte-identical sidecar and returned the
same IDs and distances for 32 held-out queries.

Separate instrumentation measured nine reopens per build and size. At
200,000 vectors, median log snapshot loading fell from 79.39 to 65.65 ms
after vectorizing finite-value checks and copying each validated row in
bulk on little-endian systems. Graph loading fell from 44.13 to 30.36 ms
after parsing directly from buffered reads and checking duplicate links
with a bitmap. Within graph loading, parsing and allocation fell from
24.94 to 12.30 ms, while the graph digest took about 16 ms in both builds.
These phase medians were measured separately from the end-to-end results.

From the repository root, build both versions and run the same startup
benchmark for each corpus size.

```sh
git worktree add --detach build/cache-scale-before 6c8f6fa
make -C build/cache-scale-before
make
for rows in 50000 100000 200000; do
  uv run --script tools/prepare_embeddings.py --dataset nytimes256 --download \
    --corpus-count "$rows" --calibration-count 32 --evaluation-count 128 --seed 20261217 \
    --expected-input-sha256 6ad5d2cde6d6a6f21528d541901304ebfd40885d6ce6afae37bccbe278254a93
  python3 -m tools.measure_log_loading "build/datasets/nytimes256-$rows.vdbemb" \
    --baseline-binary build/cache-scale-before/build/vector-db --passes 21
done
```

[Raw profiles and benchmark samples](../results/nytimes256-cache-hit-scaling.json) ·
[Benchmark source](../tools/measure_log_loading.py)

## Exact search at larger scales

Exact search keeps the best `k` rows in distance and ID order. Once the
list is full, the scan uses vectorizable float32 accumulators to test
64-coordinate prefixes against a conservatively padded cutoff. Rows that
could still place in the top `k` use the original double-precision distance
function. Direct tag-filtered scans and the planner's eligible-row scans
use the same path.

Measurements used one query thread on an Apple M4 with Apple Clang 21 at
`-O3`, Faiss 1.13.2, and top 10 squared-L2 results. Indexes and vectors
were resident before timing. Three passes used the same 128 held-out
queries per build and corpus. Exact scans returned identical IDs and
distances before and after and agreed with the independent float64 oracle.

| Corpus | Exact before p50 / p95 | Exact after p50 / p95 | Faiss FlatL2 p50 / p95 | Exact p95 speedup |
| --- | ---: | ---: | ---: | ---: |
| NYTimes, 200,000 × 256 | 19.19 / 20.62 ms | 5.11 / 6.69 ms | 3.56 / 4.22 ms | 3.08× |
| SIFT1M, 1,000,000 × 128 | 45.13 / 46.71 ms | 9.05 / 11.83 ms | 9.27 / 11.53 ms | 3.95× |

For each corpus, an unfiltered calibration compared exact p95 with HNSW
at a minimum mean recall@10 of 95%. The search breadth was frozen before
evaluation. The NYTimes policy moved from HNSW at `ef=4096` to exact,
improving held-out p95 from 14.22 to 6.69 ms and recall from 98.67% to 100%.
On SIFT1M, both builds selected HNSW at `ef=64`, which achieved 95.00%
held-out recall at 0.27 ms p95. At `ef=128` the same graph reached 98.28%
recall at 0.46 ms p95. Corpus geometry and dimension affect these
trade-offs along with row count.

To reproduce, prepare both datasets and build the benchmark libraries
from the repository root. The comparison creates the database and graph
if the supplied files are missing and checks that reused indexes contain
the same vectors. Index construction is outside the search timings.

```sh
uv run --script tools/prepare_embeddings.py --dataset nytimes256 --download \
  --corpus-count 200000 --calibration-count 32 --evaluation-count 128 --seed 20261217 \
  --expected-input-sha256 6ad5d2cde6d6a6f21528d541901304ebfd40885d6ce6afae37bccbe278254a93
uv run --script tools/prepare_embeddings.py --dataset sift128 --download \
  --corpus-count 1000000 --calibration-count 64 --evaluation-count 128 --seed 20261217 \
  --expected-input-sha256 dd6f0a6ed6b7ebb8934680f861a33ed01ff33991eaee4fd60914d854a0ca5984
git worktree add --detach build/exact-before 3ddf643
make -C build/exact-before benchmark-lib
make benchmark-lib
for data in nytimes256-200000 sift128-1000000; do
  PYTHONPATH="$PWD" uv run --script tools/measure_exact_search.py "build/datasets/$data.vdbemb" \
    --baseline-library build/exact-before/build/libvdb-benchmark.so \
    --library build/libvdb-benchmark.so --database "build/datasets/$data.vdb" \
    --faiss-index "build/datasets/$data.faiss"
done
```

[ANN-Benchmarks datasets](https://github.com/erikbern/ann-benchmarks#data-sets) ·
[NYTimes results](../results/nytimes256-exact-search.json) ·
[SIFT1M results](../results/sift1m-exact-search.json) ·
[Benchmark source](../tools/measure_exact_search.py)

## DEEP10M

DEEP10M uses the first 10 million 96-dimensional float32 image vectors
from DEEP1B, the public query file, and the Big ANN ground truth for that
crop. The benchmark checks the ground-truth distances against the supplied
vectors, then uses 64 seeded calibration queries and 128 disjoint held-out
queries. Squared L2 and top 10 are used for both engines. Timings cover
warm single-thread search calls. Index construction and loading happen
before timing.

The unfiltered comparison selects the lowest calibration p95 meeting each
recall@10 target and freezes the setting for the holdout. It also reports
an interpolated p95 at each exact target when held-out HNSW points bracket it.
The planner
comparison uses nested synthetic tags on the same real vectors, with
eligible fractions of 1%, 5%, 10%, 20%, 35%, 50%, 75%, and 100%.
Filtered ground truth is independently computed with float64 scores for
the eligible rows. The planner comparison includes the engine's exact
fallback when graph search produces fewer than ten eligible hits.

#### Independently built graphs

The Apple M4 run used Apple Clang 21 at `-O3` and Faiss 1.13.2.
Both indexes used `M=12` and `efConstruction=96`. Vector DB built
serially and Faiss built with six threads. Each search used one thread.
Both exact scans matched the reference top ten for all 128 held-out
queries. Vector DB exact was 206.64 ms p50 and 361.47 ms p95. Faiss FlatL2
was 145.09 ms p50 and 205.84 ms p95.

| Held-out HNSW recall@10 | Vector DB p95 | Faiss p95 |
| ---: | ---: | ---: |
| 95%, interpolated | 4.26 ms | 0.90 ms |
| 99%, interpolated | 7.73 ms | 2.73 ms |
| 99.69%, measured | 15.57 ms | 10.46 ms |

The 99.69% point used `ef=2048` in both engines. On the held-out set,
`ef=1024` gave Vector DB 99.22% recall at 8.37 ms p95, and
`ef=768` gave Faiss 99.06% recall at 2.77 ms. The 64-query calibration
selected `ef=1536` and `ef=4096` respectively for the 99% target.
The saved results include both frozen settings and the full
held-out recall and latency curves.

#### Planner on the Vector DB graph

| Eligible rows | 95% target route | Held-out recall / p95 | 99% target route | Held-out recall / p95 |
| ---: | --- | ---: | --- | ---: |
| 100,000 (1%) | Exact fallback | 100% / 23.12 ms | Exact fallback | 100% / 23.12 ms |
| 500,000 (5%) | HNSW, `ef=1024` | 97.89% / 8.79 ms | HNSW, `ef=4096` | 99.45% / 21.25 ms |
| 1,000,000 (10%) | HNSW, `ef=1024` | 98.59% / 10.28 ms | Exact fallback | 100% / 116.38 ms |
| 2,000,000 (20%) | HNSW, `ef=1024` | 98.67% / 13.45 ms | HNSW, `ef=4096` | 99.69% / 32.42 ms |
| 3,500,000 (35%) | HNSW, `ef=384` | 96.95% / 6.41 ms | HNSW, `ef=4096` | 99.69% / 36.22 ms |
| 5,000,000 (50%) | HNSW, `ef=256` | 95.47% / 4.63 ms | HNSW, `ef=2048` | 99.69% / 19.00 ms |
| 7,500,000 (75%) | HNSW, `ef=384` | 98.05% / 6.46 ms | HNSW, `ef=1536` | 99.84% / 20.03 ms |
| 10,000,000 (100%) | HNSW, `ef=320` | 96.88% / 7.04 ms | HNSW, `ef=1536` | 99.61% / 9.94 ms |

Both targets first used HNSW alone at 5% eligible. At 1%, the selected
`ef=64` returned too few eligible candidates on every query and the
engine completed each search with exact fallback. Direct exact search
at 1% took 14.35 ms p95. At the 99% target, the selected `ef=32` at 10%
also fell back on every query. Both targets used HNSW throughout the
tested 20% to 100% buckets. These choices depend on the corpus and the
synthetic tag distribution.

Download only the first 3,840,000,008 bytes of the base file. It retains
the original one-billion-row header and the first ten million rows.

```sh
mkdir -p build/deep10m
curl --fail --location --range 0-3840000007 --max-filesize 3840000008 \
  https://storage.yandexcloud.net/yandex-research/ann-datasets/DEEP/base.1B.fbin \
  -o build/deep10m/base.first-10m.fbin
curl --fail --location \
  https://storage.yandexcloud.net/yandex-research/ann-datasets/DEEP/query.public.10K.fbin \
  -o build/deep10m/query.public.10K.fbin
curl --fail --location \
  https://dl.fbaipublicfiles.com/billion-scale-ann-benchmarks/GT_10M/deep-10M \
  -o build/deep10m/deep-10M.gt
make
make benchmark-lib
export PYTHONPATH="$PWD"
uv run --script tools/measure_deep10m.py build/deep10m fixture
build/vector-db session build/deep10m/deep-10m.vdb 10 --ef 64 </dev/null
uv run --script tools/measure_deep10m.py build/deep10m faiss-build --build-threads 6
uv run --script tools/measure_deep10m.py build/deep10m oracle
uv run --script tools/measure_deep10m.py build/deep10m compare > build/deep10m/unfiltered.json
uv run --script tools/measure_deep10m.py build/deep10m planner \
  --comparison build/deep10m/unfiltered.json > build/deep10m/planner.json
```

To isolate query execution, the benchmark can also give both engines the
same Faiss-built adjacency lists and read the same float32 vector buffer.
The adapter is a benchmark library. The regular executable builds and
loads its own graph.

The shared-graph run used an Apple M4, Apple Clang 21 at `-O3`, and Faiss
1.13.2. Faiss built the graph with `M=12`, `efConstruction=96`, and six
construction threads. The held-out measurements below used one search
thread. Both engines attained the same recall at each of the reported
HNSW settings.

| Search | Held-out recall@10 | Vector DB p50 / p95 | Faiss p50 / p95 |
| --- | ---: | ---: | ---: |
| Exact | 100% | 137.71 / 210.33 ms | 90.12 / 105.06 ms |
| HNSW, `ef=192` | 95.63% | 1.54 / 1.72 ms | 0.50 / 0.63 ms |
| HNSW, `ef=768` | 99.06% | 3.14 / 4.04 ms | 1.73 / 2.03 ms |
| HNSW, `ef=4096` | 99.84% | 10.43 / 15.94 ms | 17.25 / 19.43 ms |

For precise 95% and 99% recall targets, interpolation on the held-out
HNSW frontier estimates p95 at 1.72 and 3.97 ms for Vector DB and 0.57
and 1.94 ms for Faiss. The native graph build was active during this
shared-graph experiment. A separate exact-only run paused construction
and measured 377.83 and 76.44 ms p95 with each engine's input storage.

#### Planner on the shared graph

| Eligible rows | 95% target route | Held-out recall / p95 | 99% target route | Held-out recall / p95 |
| ---: | --- | ---: | --- | ---: |
| 100,000 (1%) | Exact | 100% / 6.68 ms | Exact | 100% / 6.68 ms |
| 500,000 (5%) | HNSW, `ef=1024` | 97.34% / 6.35 ms | Exact | 100% / 30.59 ms |
| 1,000,000 (10%) | HNSW, `ef=1024` | 99.06% / 20.30 ms | Exact | 100% / 83.51 ms |
| 2,000,000 (20%) | HNSW, `ef=768` | 98.28% / 8.26 ms | HNSW, `ef=4096` | 99.69% / 18.80 ms |
| 3,500,000 (35%) | HNSW, `ef=1024` | 99.06% / 24.11 ms | HNSW, `ef=4096` | 99.69% / 24.62 ms |
| 5,000,000 (50%) | HNSW, `ef=384` | 97.73% / 6.69 ms | HNSW, `ef=1536` | 99.61% / 16.82 ms |
| 7,500,000 (75%) | HNSW, `ef=768` | 99.14% / 8.03 ms | HNSW, `ef=1536` | 99.53% / 14.83 ms |
| 10,000,000 (100%) | HNSW, `ef=320` | 97.42% / 2.24 ms | HNSW, `ef=4096` | 99.84% / 15.94 ms |

The first tested HNSW bucket is 5% at the 95% target and 20% at the 99%
target. These are calibrated choices for the shared topology and the
seeded synthetic tag distribution. The held-out run used the settings
chosen on calibration.

```sh
make benchmark-shared-faiss
uv run --script tools/measure_deep10m.py build/deep10m compare --shared-faiss-graph \
  --library build/libvdb-shared-faiss.so > build/deep10m/shared-unfiltered.json
uv run --script tools/measure_deep10m.py build/deep10m planner --shared-faiss-graph \
  --library build/libvdb-shared-faiss.so \
  --comparison build/deep10m/shared-unfiltered.json > build/deep10m/shared-planner.json
```

[Big ANN dataset definition](https://github.com/harsha-simhadri/big-ann-benchmarks/blob/main/benchmark/datasets.py#L313-L338) ·
[Independent graph results](../results/deep10m-independent-graphs.json) ·
[Shared-graph results](../results/deep10m-shared-graph.json) ·
[Benchmark source](../tools/measure_deep10m.py)

## Five-engine DEEP10M comparison

All five engines used the same 10 million DEEP vectors and 128 held-out
queries. Each engine loaded its own index and used one search worker.
The chart reports p95 at 95% and 99% recall@10 by interpolating across
measured settings. LanceDB used IVF-HNSW-SQ with 128 partitions and
full-precision refinement. Vector DB, Faiss, hnswlib and USearch used
float32 HNSW with `M=12` and construction breadth 96. Vector DB used
`--reorder-graph`. Timings cover warm queries after opening the index
and preparing its layout.

| Engine | Estimated p95 at 95% recall@10 | Estimated p95 at 99% recall@10 |
| --- | ---: | ---: |
| Vector DB HNSW | 0.39 ms | 1.30 ms |
| Faiss HNSWFlat | 0.55 ms | 2.20 ms |
| hnswlib | 0.62 ms | 2.46 ms |
| USearch HNSW | 3.16 ms | 7.07 ms |
| LanceDB IVF-HNSW-SQ | 21.03 ms | 69.01 ms |

[Homepage DEEP10M chart](../results/vector-db-deep10m.png) ·
[Full comparison chart](../results/vector-db-comparison.png)

### ARM64 distance scoring on DEEP10M

In a seven-second Apple M4 profile at `ef=256`, the portable cutoff
screen occupied 1,836 of 5,836 search-thread samples. The ordered
distance function occupied another 503 samples. Together they accounted
for about 40% of the sampled thread time. The 96-dimensional workload
used a float32 screen followed by an ordered double sum for survivors.

The ARM64 HNSW scorer now batches four 96-dimensional neighbors using
the same distance bounds as the 256-dimensional path. It recomputes
overlapping bounds in ordered double precision and reports ordered
double distances for the returned hits. The paired replay used one
cached graph and returned identical ranked IDs and distances at
`ef=192,256,768,1024,1536` for all 128 held-out queries. [Profile counts and before/after results](../results/deep10m-arm64-simd.json)

| Vector DB recall@10 | Baseline p95 | Batched p95 | p95 reduction |
| --- | ---: | ---: | ---: |
| 95% | 0.860 ms | 0.649 ms | 24.5% |
| 99% | 2.328 ms | 1.727 ms | 25.8% |

### ARM64 candidate queue on DEEP10M

In a seven-second profile of the batched ARM64 search at `ef=256`,
the admission and heap functions occupied 3,620 of 5,903 search-thread
samples (61.3%). At up to 256 candidates, 96-dimensional search now
shares one sorted list between expansion and result selection. A SIMD
cutoff check rejects clearly worse lanes before they reach the queue.
Larger searches still use the heaps and share the batch cutoff check.

The paired replay used the same cached graph and returned identical
IDs and ordered distances at `ef=192,256,768,1024` for all 128 queries.
The p95 fell by 14.5% at `ef=192` and 6.4% at `ef=256`, the settings
bracketing 95% recall in the updated sweep.
[Profile and paired results](../results/deep10m-arm64-shortlist.json)

| Recall@10 | Previous Vector DB p95 | Updated Vector DB p95 | hnswlib p95 |
| --- | ---: | ---: | ---: |
| 95% | 1.009 ms | 0.503 ms | 0.683 ms |
| 99% | 1.931 ms | 1.974 ms | 2.411 ms |

In a separate repeat with both indexes resident, query order alternated
between the two engines. At 95% recall, Vector DB measured 1.467 ms p95
and hnswlib measured 2.368 ms. At 99% recall, Vector DB measured 4.644 ms
p95 and hnswlib measured 5.524 ms.

The rerun swept search breadth for both Vector DB builds and hnswlib.
The other engines replayed settings bracketing the targets from the
previous study, with a full sweep if the replay missed a bracket.
Each setting used the median of three warm passes.
[Candidate queue comparison data](https://github.com/andrei-tara/vector-db/blob/d70828c635414d05e7cf57cdc8dba9aacbc9c1bc/results/vector-db-deep10m-peer-comparison.json)

### ARM64 heap comparisons at high recall

On an Apple M4, seven-second profiles of the published build at `ef=768`
and `ef=1024` attributed 35% and 37% of main-thread samples to candidate
admission and heap routines. These settings bracketed 99% recall@10.
The C implementation now specializes the comparison direction for each
heap and inlines comparisons between disjoint SIMD distance bounds.
Overlapping bounds and overflow still use ordered double precision.

The paired run alternated build order on the same open graph with one
workspace per build. All 128 queries returned identical ranked IDs and
distances at `ef=192,256,640,768,1024,1536`.

| Search breadth | Recall@10 | Before p50 | After p50 | Before p95 | After p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `ef=768` | 98.83% | 1.34 ms | 1.23 ms | 2.74 ms | 2.46 ms |
| `ef=1024` | 99.22% | 2.21 ms | 1.87 ms | 4.60 ms | 4.63 ms |

Interpolating between these two settings gives 1.73 → 1.51 ms p50
and 3.55 → 3.41 ms p95 at 99% recall in the paired run.

The heap comparison used full breadth sweeps for Vector DB, Faiss, hnswlib,
and USearch. LanceDB replayed the four settings that bracketed the two
targets. The separate Vector DB sweeps measured 4.39 → 2.92 ms p95 at
99% recall and 0.74 → 1.34 ms at 95%. [Heap comparison data](https://github.com/andrei-tara/vector-db/blob/db48e4b3f21cd84b0d952abc1fae72a7d9014e3d/results/vector-db-deep10m-peer-comparison.json)

A seven-pass repeat alternated search-breadth order. At 95% recall, the
estimated p95 was 0.83 ms for Vector DB, 1.23 ms for Faiss, and 1.51 ms
for hnswlib. At 99% recall, the estimates were 2.76 ms, 3.78 ms, and
5.56 ms, respectively. The 95% ranking changed between the sweep and
the repeat. [Profile counts and benchmark samples](../results/deep10m-arm64-heap-comparisons.json)

### HNSW row locality on DEEP10M

Vector DB groups up to 128 graph rows at a time in breadth-first order
from the graph entry and subsequent unassigned rows. It moves each vector,
ID, tag, and base adjacency list together. It remaps edge targets and the
entry position while preserving the neighbor list order and graph layers.
[Graph reordering study](https://papers.neurips.cc/paper_files/paper/2022/hash/fb44a668c2d4bc984e9d6ca261262cbb-Abstract-Conference.html)

The layout is opt-in for an HNSW snapshot. It uses two temporary 32-bit
row maps and releases them before serving queries. Exact fallback uses
the current snapshot's row positions. [Usage](usage.md#reopen-an-hnsw-index)

On Apple M4, reordering DEEP10M took 3.00 seconds and used 76.3 MiB
for the temporary maps. The same 39,062 sampled base-layer neighborhoods
spanned an average of 19.91 logical 16 KiB vector pages in log order and
17.62 after reordering. Query timings exclude layout preparation.

The same cached graph returned identical ranked IDs and distances for
all 128 held-out queries at 18 breadth settings. The five-engine chart
uses fresh breadth sweeps for Vector DB, Faiss, and hnswlib. USearch and
LanceDB replayed the settings that bracketed the targets.

| Recall@10 | Log-order p95 | Reordered p95 | p95 reduction |
| --- | ---: | ---: | ---: |
| 95% | 0.462 ms | 0.388 ms | 16.0% |
| 99% | 1.442 ms | 1.298 ms | 10.0% |

[Same-graph timings and locality measurements](../results/deep10m-hnsw-row-locality.json)

### Reopening a persisted HNSW layout

The `--reorder-graph` path saves the graph and its reordered rows to
`FILE.hnsw.layout`. On a hit, Vector DB checks the log fingerprint and
loads the saved arrays directly. This skips decoding the log's vector
records, loading the original adjacency sidecar, and reordering the rows.

On Apple M4, the repeated DEEP10M benchmark measured a median reopen of
**4.75 seconds**, down from **10.96 seconds** when reordering on each
open. The preceding three-pass run measured 5.09 versus 10.81 seconds.
Both measurements time the C snapshot and graph open with the system's
file cache left in place. The layout occupies 4.92 GiB. The first CLI
open, including creating and publishing the sidecar, took 21.39 seconds.

The paired warm run kept both layouts resident and alternated query
order. All 128 queries returned identical ranked IDs and distances at
each of four breadths. Separate runs immediately after reopening had
higher p95 on the persisted path. An alternating fresh-process repeat
with a full warmup pass at each breadth showed mixed p95 changes.

| Search breadth | Recall@10 | Reorder on open p50 / p95 | Persisted p50 / p95 |
| --- | ---: | ---: | ---: |
| `ef=192` | 94.45% | 0.473 / 0.956 ms | 0.464 / 0.865 ms |
| `ef=256` | 95.94% | 0.450 / 0.789 ms | 0.441 / 0.836 ms |
| `ef=768` | 98.83% | 1.065 / 1.621 ms | 1.103 / 1.781 ms |
| `ef=1024` | 99.22% | 1.360 / 2.837 ms | 1.345 / 2.623 ms |

The DEEP10M copy rejected the stale layout after row 10,000,001 was
appended. Exact search returned the new row at distance zero. The CLI
integration tests also verify regeneration on a small fixture, partial
tail handling, same-length log changes, and recovery from a damaged
sidecar. [Reopen and warm-query samples](../results/deep10m-hnsw-layout-cache.json)

Run against a [DEEP10M fixture](#deep10m) with its original graph sidecar.
`--paired-warm` keeps two full indexes in memory.

```sh
git worktree add --detach build/layout-before 88b358c
make -C build/layout-before benchmark-lib
make benchmark-lib
export PYTHONPATH="$PWD"
uv run --python 3.12 --script tools/measure_layout_cache.py build/deep10m \
  --baseline-library build/layout-before/build/libvdb-benchmark.so --paired-warm
```

### Profiling persisted layout reopen

Buffered reads were the largest cost on DEEP10M. In three alternating
profiles on Apple M4, the sequential build spent a median 1.18 seconds
reading the 4.92 GiB sidecar and 1.11 seconds reading the log prefix. The
sidecar and log XXH64 passes took 0.72 and 0.50 seconds, respectively.
Adjacency validation took 0.38 seconds.

Vector DB now reads and validates the sidecar while a worker verifies
the log fingerprint. The length check still runs before either scan, so
a complete append rejects the stale cache immediately. The base adjacency
validation also uses a maximum-ID reduction that the compiler vectorized
on ARM64.

With both builds reopening the same sidecar, the uninstrumented median
fell from **3.68 to 3.10 seconds** across three opens per build. The earlier
4.75-second result came from a separate run. Query timings below come from
three passes per breadth after warming all 128 held-out queries. The paired
test also returned identical IDs and distances at all four breadths.

| Search breadth | Recall@10 | Sequential p50 / p95 | Overlapped p50 / p95 |
| --- | ---: | ---: | ---: |
| `ef=192` | 94.45% | 0.236 / 0.364 ms | 0.254 / 0.428 ms |
| `ef=256` | 95.94% | 0.365 / 0.649 ms | 0.335 / 0.537 ms |
| `ef=768` | 98.83% | 0.881 / 1.303 ms | 0.889 / 1.257 ms |
| `ef=1024` | 99.22% | 1.339 / 2.121 ms | 1.192 / 1.857 ms |

An append to a DEEP10M copy invalidated its layout, and exact search
returned row 10,000,001 at distance zero. The integration suite verified
cache regeneration, partial tails, and same-length log changes.
[Stage timings and query samples](../results/deep10m-hnsw-layout-reopen-profile.json)

```sh
git worktree add --detach build/layout-sequential d8fe493
make -C build/layout-sequential benchmark-lib
make benchmark-lib
export PYTHONPATH="$PWD"
uv run --python 3.12 --script tools/measure_layout_cache.py build/deep10m \
  --baseline-library build/layout-sequential/build/libvdb-benchmark.so \
  --persisted-baseline --paired-warm
```

### Memory-mapped layout reopen

Vector DB maps the vectors, tags, and adjacency arrays from the existing
layout sidecar. It copies IDs and nodes into aligned storage. DEEP10M
maps about 4.55 GiB of arrays that previously had separate heap buffers.
Both checksums run before the snapshot is returned. The sidecar checksum
reads ahead in bounded chunks and hashes each range in the view to bring
its pages into the mapping before search.

The comparison alternated seven reopens per build on Apple M4 using the
same sidecar and leaving the system file cache in place. Each reopen
timed one held-out query at `ef=1024` on a fresh search workspace.
The warm timings use three passes after warming all 128 held-out queries.

| DEEP10M metric | Buffered | Mapped |
| --- | ---: | ---: |
| Median reopen | 3.176 s | 3.003 s |
| Median first query | 21.44 ms | 7.67 ms |
| Median reopen plus first query | 3.205 s | 3.010 s |
| Warm p95 at 95.94% recall@10 | 0.451 ms | 0.372 ms |
| Warm p95 at 99.22% recall@10 | 1.379 ms | 1.292 ms |

The seven mapped first queries ranged from 4.94 to 494.55 ms, compared
with 3.15 to 29.36 ms in the buffered build. Warm p95 varied by breadth
when both layouts were resident. The mapped and buffered builds returned
identical rankings and distances for all 128 queries at four breadths.

After appending row 10,000,001 to a DEEP10M copy, the new open rejected
the stale layout and exact search found the new row at distance zero.
A smaller integration test also verifies that a live session retains its
old snapshot across a rebuild and sees the new row after refresh.
[Reopen, first-query, and warm-query samples](../results/deep10m-hnsw-mmap.json)

```sh
git worktree add --detach build/layout-buffered 25fb62d
make -C build/layout-buffered benchmark-lib
make benchmark-lib
export PYTHONPATH="$PWD"
uv run --python 3.12 --script tools/measure_layout_cache.py build/deep10m \
  --baseline-library build/layout-buffered/build/libvdb-benchmark.so \
  --persisted-baseline --paired-warm --reopen-passes 7
```

### Reproduce the DEEP10M chart

Run this command from the repository root using the
[saved DEEP10M results](../results/vector-db-deep10m-peer-comparison.json).

```sh
uv run --python 3.12 --script tools/plot_engine_comparison.py \
  results/vector-db-deep10m-peer-comparison.json results/vector-db-deep10m.png
```

### Rerun the five-engine benchmark

Prepare the [DEEP10M fixtures](#deep10m) and existing Vector DB and Faiss
indexes before running the peer benchmark. Build the peer indexes once,
then run the search measurements with the builders idle.

```sh
make benchmark-lib
export PYTHONPATH="$PWD"
uv run --python 3.12 --script tools/measure_deep10m_peers.py build/deep10m build hnswlib --threads 3
uv run --python 3.12 --script tools/measure_deep10m_peers.py build/deep10m build usearch --threads 7
LANCE_CPU_THREADS=3 LANCE_IO_THREADS=2 uv run --python 3.12 --script \
  tools/measure_deep10m_peers.py build/deep10m build lancedb
uv run --python 3.12 --script tools/measure_deep10m_peers.py build/deep10m measure vdb --reorder-graph \
  > build/deep10m/peers/vdb.json
for engine in faiss hnswlib usearch lancedb; do
  uv run --python 3.12 --script tools/measure_deep10m_peers.py build/deep10m measure "$engine" \
    > "build/deep10m/peers/$engine.json"
done
```

Add `--replay results/vector-db-deep10m-peer-comparison.json` to a
`measure` command to time only the settings that bracket the two saved
recall targets over the same held-out queries.

Render the recorded comparisons from their saved measurements.

```sh
uv run --python 3.12 --script tools/plot_engine_comparison.py \
  results/vector-db-deep10m-peer-comparison.json \
  results/vector-db-sift1m-comparison.json \
  results/glove25-engine-comparison.csv results/vector-db-comparison.png
```

## HNSW workspaces on DEEP10M

Read sessions and batch searches keep a workspace for each open HNSW
snapshot. It holds the visit markers and reuses candidate buffers.
The original workspace comparison below used a 32-bit marker per row,
or 40 MB at 10M. The [v0.1.8 visit flags](architecture.md#hnsw-distance-scoring)
use 2.5 MB at that size. Each workspace belongs to one search worker.
Refresh creates a workspace for the replacement snapshot, and a failed
refresh leaves the current session usable.

The paired benchmark opens the existing graph once and alternates the
previous engine and the workspace path on the same held-out queries. It
compares top-10 IDs and distances for every timed pair. The Faiss
comparison uses independently built indexes and the same query splits as
the earlier DEEP10M run.

Every paired search returned identical IDs and squared distances. The
table gives median p95 across three alternating passes over 128 held-out
queries on an Apple M4.

| HNSW breadth | Previous p95 | Workspace p95 | Reduction |
| ---: | ---: | ---: | ---: |
| 192 | 1.95 ms | 0.80 ms | 59% |
| 320 | 2.57 ms | 1.47 ms | 43% |
| 768 | 5.09 ms | 3.37 ms | 34% |
| 1024 | 4.45 ms | 3.18 ms | 29% |
| 1536 | 6.14 ms | 5.07 ms | 18% |

| Unfiltered HNSW recall@10 | Vector DB estimated p95 | Faiss estimated p95 |
| ---: | ---: | ---: |
| 95% | 1.05 ms | 0.55 ms |
| 99% | 3.25 ms | 2.19 ms |

The matched-recall estimates interpolate between measured points on the
held-out frontier. Both engines used one search thread and reused their
existing indexes.

For the filtered comparison, both engines use the same eligible row sets
and recall thresholds. Vector DB uses its planner search and exact
fallback. Faiss uses an HNSW bitmap selector and an ID-array selector for
exact search. The Faiss measurement also includes exact fallback when
graph search returns fewer than ten hits.
[Faiss search selectors](https://github.com/facebookresearch/faiss/wiki/Setting-search-parameters-for-one-query#searching-in-a-subset-of-elements)

The filtered planner selected the lowest calibration p95 among exact
search and HNSW breadths from 256 through 6144 that met a 99% recall
target. These timings and recall values are from the separate holdout.

| Eligibility | Vector DB route and recall | Vector DB p95 | Faiss route and recall | Faiss p95 |
| ---: | --- | ---: | --- | ---: |
| 1% | Exact, 100% | 8.55 ms | Exact, 100% | 10.26 ms |
| 5% | HNSW `ef=4096`, 99.45% | 11.96 ms | HNSW `ef=6144`, 99.61% | 43.73 ms |
| 10% | HNSW `ef=6144`, 99.84% | 17.16 ms | Exact, 100% | 93.18 ms |

At 5% eligibility the Vector DB p95 was 3.66× faster at the shared
recall target. At 10% the Faiss calibration selected exact search from
the tested breadths. The results apply to the seeded synthetic tag sets.

After preparing the [DEEP10M fixtures](#deep10m), run these commands from
the repository root at `a2f9f59` to reproduce the workspace timings.

```sh
git worktree add --detach build/workspace-before e5fcbc3
make -C build/workspace-before benchmark-lib
make benchmark-lib
export PYTHONPATH="$PWD"
uv run --script tools/measure_deep10m.py build/deep10m compare
uv run --script tools/measure_hnsw_workspace.py build/deep10m paired \
  --baseline-library build/workspace-before/build/libvdb-benchmark.so
uv run --script tools/measure_hnsw_workspace.py build/deep10m vdb-filter
uv run --script tools/measure_hnsw_workspace.py build/deep10m faiss-filter
```

[Raw workspace results](../results/deep10m-hnsw-workspace.json) ·
[Workspace benchmark source](../tools/measure_hnsw_workspace.py)

## HNSW distance screening on DEEP10M

Once the HNSW candidate heap fills, the search checks each candidate's
squared L2 distance in 32-coordinate blocks against a padded cutoff. It
skips candidates whose partial distance already exceeds the cutoff and
uses the original ordered double sum for survivors. This applies to the
query's base-layer walk for vectors of at least 96 dimensions.

Two Apple Clang 21 `-O3` builds shared the same resident graph on an Apple
M4 and reused one search workspace each. The benchmark reports median p95
across three alternating passes over 128 held-out DEEP10M queries per
workload, with a single search thread and `k=10`. Every paired search
returned identical ranked IDs and squared distances. Neither build used
exact fallback for these queries. The filtered rows use seeded synthetic tags.

| Eligible rows | HNSW `ef` | Recall@10 | Before p95 | Screened p95 | Reduction |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 100% | 192 | 94.45% | 0.65 ms | 0.43 ms | 33% |
| 100% | 1024 | 99.22% | 4.26 ms | 2.52 ms | 41% |
| 5% | 4096 | 99.45% | 10.89 ms | 7.05 ms | 35% |
| 10% | 6144 | 99.84% | 17.27 ms | 12.22 ms | 29% |

Prepare the [DEEP10M fixtures](#deep10m) and use `4dc3388` as the candidate
build to reproduce the screening timings.

```sh
git worktree add --detach build/screen-before a2f9f59
make -C build/screen-before benchmark-lib
make benchmark-lib
export PYTHONPATH="$PWD"
uv run --script tools/measure_hnsw_workspace.py build/deep10m paired-screen \
  --baseline-library build/screen-before/build/libvdb-benchmark.so
```

[Raw distance screening results](../results/deep10m-hnsw-distance-screening.json)

## Compact HNSW adjacency on DEEP10M

The compact graph stores internal neighbor row positions in 32 bits on
DEEP10M. Both Apple Clang 21 `-O3` builds loaded the same existing sidecar on
an Apple M4. Each build opened its own graph representation over one shared
vector snapshot and used one persistent search workspace.

| Memory metric | 64-bit neighbors | 32-bit neighbors |
| --- | ---: | ---: |
| Base adjacency allocation | 1,920.00 MB | 960.00 MB |
| Upper adjacency allocation | 87.24 MB | 43.62 MB |
| Graph node and adjacency arrays | 2,327.24 MB | 1,323.62 MB |
| Median process peak RSS | 5.75 GB | 5.33 GB |

The graph reserves 240,000,000 base slots and 10,904,916 upper slots. The
array byte counts come from the C graph allocations. RSS is the median of
three fresh processes per build, each opening the existing cache and running
one query at `ef=1024`. The raw file records the variation across processes.

Each paired latency run timed three alternating passes over the same 128
held-out queries per workload, using a single search thread and `k=10`.
All paired searches returned identical ordered IDs and squared distances.
Absolute p95 varied across repetitions, and the filtered p95 changes went
in opposite directions across the two runs.

| Eligible rows | HNSW `ef` | Recall@10 | Run 1 p95, 64 → 32 bits | Run 2 p95, 64 → 32 bits |
| ---: | ---: | ---: | ---: | ---: |
| 100% | 192 | 94.45% | 0.54 → 0.55 ms | 0.49 → 0.42 ms |
| 100% | 1024 | 99.22% | 2.28 → 2.07 ms | 11.68 → 10.06 ms |
| 5% | 4096 | 99.45% | 19.35 → 21.73 ms | 17.74 → 16.49 ms |
| 10% | 6144 | 99.84% | 12.84 → 13.43 ms | 12.15 → 11.49 ms |

With one graph per process, the unfiltered `ef=1024` workload at 99.22%
recall measured 1.94–2.14 ms p95 with compact adjacency and 1.92–3.66 ms
with the 64-bit layout. The direction of the change depended on run order.

Prepare the [DEEP10M fixtures](#deep10m) and use the existing sidecar.

```sh
git worktree add --detach build/layout-before 4dc3388
make -C build/layout-before all benchmark-lib
make all benchmark-lib
export PYTHONPATH="$PWD"
uv run --script tools/measure_hnsw_workspace.py build/deep10m paired-layout \
  --baseline-library build/layout-before/build/libvdb-benchmark.so
uv run --script tools/measure_hnsw_workspace.py build/deep10m layout-memory \
  --binary build/vector-db --baseline-binary build/layout-before/build/vector-db
uv run --script tools/measure_hnsw_workspace.py build/deep10m single-layout \
  --library build/layout-before/build/libvdb-benchmark.so
uv run --script tools/measure_hnsw_workspace.py build/deep10m single-layout
```

Repeat the last two commands in reverse order to check sensitivity to process order.

[Raw compact adjacency results](../results/deep10m-hnsw-compact-adjacency.json)

## Optimization order

| Priority | Proposed change | How to judge it |
| --- | --- | --- |
| 1 | The reusable writer, duplicate-ID index and synced batches are implemented. Extend measurements to larger batches and recovery under disk pressure. | Compare rows/s and p95 at 1k, 25k, and 100k inserts. Record sync boundaries. Interrupt writers and verify the resulting file, duplicate handling, and old-format compatibility. |
| 2 | Build per-tag posting lists for selective scans and compare predicate-aware traversal with exact fallback. [ACORN](https://arxiv.org/abs/2403.04871) | Compare recall, latency, visited rows, and fallback rate per filter bucket on both independent tags and embedding-correlated tags. Calibrate on separate queries. |
| 3 | Compare the current prefix layout with PCA-ordered distance refinement and compressed candidate scoring on wider embeddings. [Panorama](https://arxiv.org/abs/2510.00566) · [RaBitQ](https://arxiv.org/abs/2405.12497) | Compare recall–latency curves, bytes per vector, build cost, and peak RSS. Report single-thread latency separately from batched throughput. |

### Read-session lifecycle

The engine copies validated records into a snapshot while holding the read
lock, then releases it before loading or building the graph. The session can search this
snapshot while other processes append. `refresh()` replaces the snapshot and
reports its record count once the replacement is ready.

### Benchmark expansion

- Keep the existing GloVe-25 run as a regression benchmark. Add a public
  128-dimensional SIFT workload and a 384- or 768-dimensional text-retrieval
  corpus. Begin with 25k and 100k vectors and report the largest tested scale.
  Preserve a separate calibration and evaluation split in each workload.
- For vector-library comparisons, retain Faiss and add hnswlib or USearch in
  the same process. For filtered search, compare SQLite with sqlite-vec
  partition keys on the identical eligible set. Add pgvector or Qdrant
  measurements with client round trips and durability settings reported
  separately.
- Capture clean-process starts, in-process single searches, batch throughput,
  durable ingest, index build time, peak RSS, and file/index size. Plot the
  recall–latency frontier and call out hardware, thread counts, data checksums,
  and timing boundaries. Compare approximate configurations at matched
  held-out recall. [ANN-Benchmarks](https://github.com/erikbern/ann-benchmarks) ·
  [Big ANN filtered-search track](https://big-ann-benchmarks.com/)

## Reference projects

| Project | Pattern to adopt |
| --- | --- |
| sqlite-vec | Lead with an executable local example and refer readers to dedicated usage docs. Its partition-key guidance is a concrete baseline for selective scans. [Repository](https://github.com/asg017/sqlite-vec) · [vec0 documentation](https://alexgarcia.xyz/sqlite-vec/features/vec0.html) |
| Faiss | Separate getting started, index choice, and experiments. Compare search speed together with quality, memory, and build cost. Measure batched throughput separately from single-query latency. [Repository](https://github.com/facebookresearch/faiss) · [Performance guide](https://github.com/facebookresearch/faiss/wiki/How-to-make-Faiss-run-faster) |
| LanceDB | Use an application-shaped quickstart that writes rows and runs a filtered query. Study how the search guide documents exact baselines and reranking knobs. [Repository](https://github.com/lancedb/lancedb) · [Lance search guide](https://lance.org/guide/vector_search/) |
| Qdrant | Document how eligible volume drives scan-versus-index decisions. Its payload indexes and filter-aware graph edges provide references for representing filters inside the search path. [Indexing guide](https://qdrant.tech/documentation/manage-data/indexing/) |
| pgvector | Study bounded iterative scans for highly selective filters and partial indexes for frequent categories. Expose the route and its costs in the docs. [Filtering guide](https://github.com/pgvector/pgvector#filtering) |
| hnswlib and USearch | Use hnswlib’s save/load API as a reference for index reuse. Evaluate USearch as a hardware-aware baseline for runtime SIMD dispatch and lower-precision distances. [hnswlib](https://github.com/nmslib/hnswlib) · [USearch](https://github.com/unum-cloud/usearch) |
