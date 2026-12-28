# Live refresh with a synced writer on Linux x86-64

29 December 2026 · [All measurements](report.md) · [Reproduction](../../../docs/live-validation.md)

The v0.1.9 development build (`2a9080f`) reduced the time a writer
waited during incremental HNSW refresh at both sizes. All 12 fixed-work
comparisons after adoption showed higher paired throughput and lower
p95 and p99 latency than v0.1.8 (`9df280b`). Rankings matched v0.1.8
at every audited generation.

## How long the writer waited

Medians across the six workloads per size. Each workload contributed
one live sample per engine. The writer measure is the full SDK call,
including synchronization. It starts about 10 ms into the first refresh.

| Rows | v0.1.8 refresh | Candidate refresh | v0.1.8 write | Candidate write | Write reduction |
|---|---:|---:|---:|---:|---:|
| 1M | 910 ms | 256 ms | 917 ms | 86 ms | 90.6% |
| 10M | 14.47 s | 2.24 s | 14.48 s | 740 ms | 94.9% |

In all 12 live cases the candidate acknowledged the racing write before
the controller’s first refresh lookup. v0.1.8 did so in none. At 10M
and 99% recall with eight readers, exposing addition 2,049 took 2.34 s
on the second refresh, down from 33.18 s. From the start of the racing
write through its first successful lookup, elapsed time fell from
49.19 s to 4.62 s.

## Search with eight readers

Live QPS covers the writes and refreshes. The final three columns show
the median paired change from v0.1.8 after readers adopted the update.
Negative latency changes mean faster responses.

| Rows | Recall target | v0.1.8 live QPS | Candidate live QPS | Faiss + log live QPS | QPS change | p95 change | p99 change |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1M | 95% | 38,527 | 48,177 | 28,320 | +22.09% | −18.64% | −20.34% |
| 1M | 99% | 12,104 | 13,669 | 8,300 | +1.88% | −1.86% | −2.05% |
| 10M | 95% | 14,637 | 19,204 | 8,194 | +30.58% | −24.63% | −23.46% |
| 10M | 99% | 2,923 | 3,734 | 1,108 | +3.80% | −3.66% | −4.67% |

The earlier cache-aligned build (`3004ffa`) measured a 6.34% paired
throughput loss and a 5.88% p99 increase on the 10M eight-reader 99%
case after adoption. That led to testing transparent huge pages for
the private vector copy. The [earlier 1M](aligned/1m.jsonl) and
[10M](aligned/10m.jsonl) runs remain available separately. The results
above use fresh log copies for all three engines.

## Follow-up measurements

The initial 1M one-reader 95% live window showed 0.4% lower throughput
and 21.4% higher p99. Across six fresh runs, the paired changes were
−0.15% for throughput and +1.11% for p99. The p99 interval ran from
−9.18% to +12.00%. These measurements cannot rule out a smaller
first-write slowdown.

The 1M eight-reader 99% follow-up used six more fresh logs per arm
and all six engine orders. Paired live throughput increased 14.34%
and p99 decreased 11.26%. Across 36 fixed-work rounds after adoption,
throughput changed +0.25% with an interval of −0.87% to +1.43%.
That result is consistent with similar post-refresh performance.

Rankings on the final 2,049-row extension matched v0.1.8 and the cold
replay. Strict recall at ten was 95.630% and 99.399% on 1M and 95.708%
and 99.468% on 10M. Faiss also met both targets. See the [1M](1m.jsonl)
and [10M](10m.jsonl) logs, [build manifest](build.sha256) and
[checksums](evidence.sha256).

## Workload

Each comparison used the same [DEEP fixtures](../../v0.1.8/linux-x64/inputs.sha256),
96-dimensional vectors, 2,048 held-out queries, top ten results and
[calibrated search widths](../../v0.1.8/linux-x64-search/report.md).
One, four or eight foreground sessions searched a pinned generation
while a controller and a separate writer used their own cores. The
three engines ran one at a time on distinct copies. Each scale used ten
physical cores with private core scheduling, single-threaded BLAS,
an 8 GiB cgroup minimum, a 96 GiB maximum and no swap. CPU time,
storage and memory bandwidth could still vary with other work on the
machine.

The controller synced the next batch and began refreshing. A separate
thread submitted a single-row batch after a 10 ms delay. The runner
required the first refresh to see exactly the pre-probe generation and
verified its newest ID with a search. A second refresh picked up the
racing write and verified its ID. Other sessions stayed on their
previous generation throughout both refreshes. They switched together
before the quality check and equal-work measurements. The six cases
ended at 32, 64, 96, 128, 2,047 and 2,049 added rows. The fifth case
appended 1,918 rows before the probe. The last case crossed v0.1.8’s
2,048-row threshold for persisting derived caches.

Live QPS includes both writes and both refreshes, including initial
writer setup in the first case. Each primary case has one observation
and a different duration per engine. The adoption step is timed
separately. The comparisons after adoption use shuffled rounds of 2,048
queries each with all six engine orders equally represented. The two
10M eight-reader cases used 36 rounds each. The other ten used 12 each.
Together these cover 576 fixed-work windows and 1,179,648 searches.
The [report](report.md) includes descriptive paired bootstrap intervals.
Repeating queries on one host does not estimate variation across hosts.

Faiss CPU 1.16.1 used a v0.1.8 synchronized log as its writer. The
controller cloned the index before adding rows and made both updates
on that private copy while foreground queries used the original. This
avoids concurrent mutations to a searched index. Faiss visibility here
means the controller’s first successful lookup in the clone. Its write
latency measures the external log. Faiss has no native durability result
in this experiment.

## Durability and quality

The SDK still syncs every successful batch. Refresh verifies the entire
old prefix under lock and checks every new complete frame. A verified
prefix lets the builder release the database guard before copying rows
and extending the graph. A racing write may be acknowledged while the
new graph is being built and become searchable on the next refresh.
Earlier acknowledgements can increase the time from acknowledgement to
visibility even when the time from submission to visibility improves.
For example, in the 1M bulk case that interval increased from 1.02 s
to 1.77 s while submission to visibility fell from 3.67 s to 1.86 s.

The new [cache policy](../../../docs/architecture.md#shared-snapshots-and-refresh)
defers derived index persistence for up to 3,906 additions on 1M and
16,384 on 10M. Larger changes and cold starts can pay more work. The
replacement temporarily needs storage for two snapshots. Linux can
ignore the transparent huge-page hint. Recheck performance on hosts
with a different memory policy.

Each fresh-process integrity check verified the original log prefix,
all 2,049 added vectors, IDs and tags, row count and rejection of a
duplicate ID. Logs matched byte for byte across the three arms at each
scale. For quality checks, the exact reference merges the base top ten
with every added row. The [fresh-process replay](reopen.jsonl) compares
ranked IDs and strict recall. Faiss replays the log into a fresh copy
of its base index. The POSIX regression suite also exercises failed sync,
a racing write, failed graph construction and process exit immediately
after an acknowledged append. This run did not simulate physical power
loss or disk exhaustion.
