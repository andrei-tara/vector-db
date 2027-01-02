# Search and live refresh on DEEP1M and DEEP10M

[All results and intervals](report.md) · [Reproduce](../../../docs/refresh-validation.md) · [Sustained ef=96](../linux-x64-sdk/README.md) · [Recovery](../recovery/README.md)

Candidate `78138df` changes where a new HNSW hit enters the ordered
shortlist. Both Vector DB builds returned identical ranked IDs at every
audited generation. The engine uses the same log format, prefix checks,
snapshot ownership and sync-before-acknowledgement behavior as v0.1.10.

## Search with eight readers

Readers search the previous generation while the writer and refresh
controller are active. Each live window covers a batch, a refresh, a
racing one-row append and a second refresh. Each engine finishes this
work at a different time, so the live QPS entries below describe single
windows of different lengths. The repeated fixed-work comparison measures
search after every reader has adopted the new snapshot.

| Scale | Target | Live v0.1.10 | Live candidate | Live Faiss + log | Adopted v0.1.10 | Adopted candidate | Adopted Faiss + log | Paired change after adoption |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1M | 95% | 45,866 | 43,929 | 27,331 | 45,632 | 46,329 | 25,216 | +1.36% |
| 1M | 99% | 11,647 | 14,176 | 8,204 | 14,564 | 14,738 | 8,300 | +2.73% |
| 10M | 95% | 19,454 | 19,192 | 8,184 | 19,300 | 19,800 | 8,368 | +2.17% |
| 10M | 99% | 3,669 | 3,820 | 1,120 | 3,761 | 3,869 | 1,169 | +2.60% |

All rates are queries per second. The adopted rates are medians over
12 rounds on 1M and 36 on 10M. Paired changes use the median of the
candidate-to-v0.1.10 ratio within each round. These can differ from
ratios of the displayed medians. The [tables](report.md) also give p95
and p99 latency for one, four and eight readers.

Eleven of the 12 primary fixed-work comparisons had higher paired QPS.
The exception was one reader on 10M at 99% recall. Its 12 pairs gave
−1.63% QPS with a descriptive 95% bootstrap interval of −3.29% to
+1.40%. The p95 and p99 changes of +2.87% and +3.17% also had intervals
spanning zero. Individual live windows were more variable.

## Memory and refresh

Each column summarizes six primary workloads with one live observation
each. Peak RSS is the largest sampled Linux process high-water mark,
including mapped pages and the interpreter. Times are medians in milliseconds.

| Measure | 1M v0.1.10 | 1M candidate | 10M v0.1.10 | 10M candidate |
|---|---:|---:|---:|---:|
| Peak RSS in GiB | 1.186 | 1.187 | 11.387 | 11.388 |
| First refresh and lookup | 192.40 | 175.09 | 1,089.33 | 1,139.59 |
| Racing write | 49.98 | 78.41 | 414.36 | 421.34 |
| Catch-up and lookup | 127.72 | 144.22 | 1,135.66 | 1,091.94 |
| Acknowledgement to visibility | 257.59 | 228.87 | 2,132.20 | 1,922.37 |
| Start of racing write to visibility | 317.75 | 313.15 | 2,534.46 | 2,391.50 |

The memory footprint stayed close to v0.1.10. The earlier
[v0.1.9 comparison](../../v0.1.10/linux-x64-live/README.md) recorded
1.925 and 16.951 GiB for v0.1.9. Those older measurements came from a
different run. The current candidate reduced median time from write
acknowledgement to visibility on both sizes. This interval starts after
the write finishes, so it can conceal a longer wait for acknowledgement.
The final row includes both delays, summed before taking the median.
The first 1M run showed higher writer and catch-up medians. The first
10M refresh median was also higher.

## Follow-up measurements

Six fresh 1M runs repeated every live workload with each possible
engine order. The [36 paired windows](report.md#repeated-1m-refresh-and-writer-timings)
gave median changes of −0.22% for first refresh, −1.44% for the writer,
+1.60% for catch-up and +0.39% for the time from starting the write to
finding the new row. The descriptive 95% interval for that last change
was −1.19% to +2.30%. The large initial 1M writer slowdown did not repeat.

With four readers at 99%, catch-up took 2.96% longer in the six repeats.
The racing write completed 3.10% sooner. In the [12 independent runs](report.md#independent-1m-latency-check-through-128-additions)
through 128 additions, the same workload gave −0.84% catch-up time
and +6.38% writer time. Both intervals included zero. One reader at
95% showed a 5.12% catch-up increase (+1.49% to +10.73%) in those
runs. Across all 48 windows the catch-up change was +1.02% (−1.36%
to +2.87%). These tests support retaining the large refresh and memory
gains over v0.1.9, with some uncertainty about smaller changes relative
to v0.1.10. The intervals describe individual comparisons without any
adjustment for the number of workloads.

Paired live search throughput increased in each of the six 1M workloads
across repeats. Live p99 with eight readers at 99% changed by +2.13%
with a wide interval of −12.74% to +42.46%. In 36 rounds per target
after adoption, paired QPS rose 2.72% at 95% and 1.99% at 99%, while
p99 fell 5.57% and 1.76%, respectively. The [48-pair 10M follow-up](focus.jsonl)
at four readers and 95% gave +3.73% QPS, −2.70% p95 and −2.64% p99.
The follow-ups are reported separately from the primary comparisons.

## Method

The workers ran separately on Linux x86-64. Each had access to the same
11 physical cores, with one hardware thread per core, a private scheduling
group, eight reader CPUs, one writer CPU and two controller CPUs. The
harness rotated all six engine orders. Neither scale recorded quota
throttling, swap use or memory-limit hits. Host scheduling can still
introduce variation. The [build manifest](build.sha256) records both
engine digests. The benchmark checked which library each worker mapped
before timing.

The same 2,048 held-out queries used the [previous calibration](../../v0.1.8/linux-x64-search/).
The table gives search breadth and strict recall@10 for the final live
generation against exact answers including all 2,049 additions.

| Dataset | Target | Vector DB ef | Vector DB recall | Faiss ef | Faiss recall |
|---|---:|---:|---:|---:|---:|
| DEEP1M | 95% | 95 | 95.630% | 104 | 95.659% |
| DEEP1M | 99% | 394 | 99.399% | 428 | 99.307% |
| DEEP10M | 95% | 206 | 95.708% | 190 | 95.327% |
| DEEP10M | 99% | 1,149 | 99.468% | 1,556 | 99.468% |

Faiss CPU 1.16.1 used a separate v0.1.10 log for durability. Readers held
the original index while a controller cloned it and applied both updates
to the copy. This external log has no Vector DB reader contending for its
refresh lock. Its timings offer no guarantee of native Faiss persistence.

All three arms wrote identical log bytes at each scale and rejected a
duplicate ID on reopen. The [1M](1m.jsonl) and [10M](10m.jsonl) logs
contain the final checksums. [Cold replay](reopen.jsonl) checks both
recall targets again with all additions present.
