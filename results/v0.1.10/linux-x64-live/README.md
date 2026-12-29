# Incremental refresh on Linux x86-64

[All measurements](report.md) · [Replay instructions](../../../docs/refresh-validation.md) · [Guest fault tests](../recovery/README.md)

Commit `75578fa` reduced the time to refresh and catch up in all 12
workloads. Both Vector DB builds produced identical ranked IDs at each
audited generation. The candidate still reads the entire committed
prefix under lock and checks each complete new frame. The log format
and sync-before-acknowledgement rule are unchanged.

## Memory and visibility

Times below are medians across six different workloads per scale, with
one live window per workload. Percentages compare those medians. Memory
is the largest sampled process high-water mark over those windows.

| Measure | 1M v0.1.9 | 1M candidate | Reduction | 10M v0.1.9 | 10M candidate | Reduction |
|---|---:|---:|---:|---:|---:|---:|
| Peak worker RSS, GiB | 1.925 | 1.187 | 38.35% | 16.951 | 11.387 | 32.82% |
| First refresh and lookup, ms | 250.23 | 165.57 | 33.83% | 2,281.34 | 1,300.75 | 42.98% |
| Racing one-row write, ms | 80.69 | 64.35 | 20.26% | 754.84 | 401.53 | 46.81% |
| Catch-up and lookup, ms | 228.44 | 117.40 | 48.61% | 2,310.00 | 1,037.61 | 55.08% |
| Acknowledgement to visibility, ms | 384.66 | 190.46 | 50.49% | 3,810.82 | 1,741.99 | 54.29% |

The logger samples Linux `ru_maxrss` after setup and after each catch-up
before peers switch generations. It includes the interpreter, SDK,
mapped pages and prior peaks. It cannot attribute individual allocations.
The cgroup peak in the report covers all workers together.

A writer appends a row at least 10 ms into the first refresh. Its latency
includes synchronization and scheduling. The writer finished sooner in
nine of 12 workloads. Three individual writes were 1.9–3.2% slower.
The first incremental generation still copies rows from a mapped layout.
Later generations can share verified rows while keeping separate graphs.
A cold open, large update or stale builder can still require a full copy.
See the [ownership and validation rules](../../../docs/architecture.md#shared-snapshots-and-refresh).

## Search

Each entry gives median queries per second after adoption with eight
readers. Recall is strict recall@10 against the updated exact answers
at the final live generation. The [full tables](report.md) include one
and four readers, paired changes, p95 and p99 in microseconds and queries
during refresh.

| Dataset | Target | v0.1.9 | Candidate | Faiss + log | Vector DB recall | Faiss recall |
|---|---:|---:|---:|---:|---:|---:|
| DEEP1M | 95% | 46,883 | 47,774 | 28,062 | 95.630% | 95.659% |
| DEEP1M | 99% | 14,682 | 14,716 | 8,526 | 99.399% | 99.307% |
| DEEP10M | 95% | 19,249 | 19,217 | 8,357 | 95.708% | 95.327% |
| DEEP10M | 99% | 3,758 | 3,726 | 1,134 | 99.468% | 99.468% |

Across the 12 workloads, paired median QPS changes from v0.1.9 ranged
from −2.77% to +4.45% after adoption. All primary paired 95% intervals
for QPS, p95 and p99 included zero. Those intervals describe variation
within the run and do not establish equivalent latency. The live windows
differ in duration and query count across engines.

## Follow-up checks

At 1M with eight readers and 99% recall, the primary live p99 rose
from 881 to 2,472 µs in one window. The corresponding paired p99 change
after adoption was +4.29%. Six fresh runs rotated all engine orders.
Paired live p99 changed by +3.40% over those six windows, with a
descriptive interval of −23.03% to +17.61%. After adoption the 36
follow-up pairs gave −1.04% for p99 and −0.91% for QPS. These are
medians of within-round changes, which can differ from ratios of the
two engines’ median measurements. The repeat intervals include zero.

At 10M with four readers and 95% recall, three candidate rounds recorded
12–26% full CPU pressure. The primary paired QPS change was −2.77% and
the p99 interval extended to +208.23%. The [separate follow-up](focus.jsonl)
replayed the first three workloads through the same 96 added rows and
measured 48 more rounds. Peak candidate pressure fell to 9.32%.
The paired medians changed by +0.76% for QPS, −1.07% for p95 and
−0.80% for p99. All three intervals included zero. The original 12
pairs remain in the report.

## Workload and durability

The [baseline manifest](../../v0.1.9/linux-x64-live/build.sha256) supplies
the reference engine digest. The candidate and v0.1.9 used the same Release
build settings, compiler and Python SDK. All arms used the same 2,048
held-out queries, the [calibrated search breadth](../../v0.1.8/linux-x64-search/)
for each engine and target, and private copies of the original logs.
One, four and eight pinned readers search their old generation while a
writer appends and the controller refreshes twice. Peers then switch to
the latest generation before fixed-work timing. Each arm runs alone
during its timed window. All six engine orders rotate. Each worker can
use the same two controller cores. Both scales ran without recorded
CPU throttling, swap or memory-limit hits.

Faiss CPU 1.16.1 uses the v0.1.9 writer for external durability. The
controller clones the active index before adding rows, then reuses its
private clone for catch-up. The Faiss writer measures the external log
without Vector DB refresh contention. This comparison does not establish
a native Faiss durability guarantee.

The [1M](1m.jsonl) and [10M](10m.jsonl) records include the final log
hashes. A successful reopen also requires rejecting a duplicate ID. All three arms left identical
bytes per scale. [Cold replay](reopen.jsonl) validated all 2,049 added
rows and both recall targets. The final Vector DB ranked IDs also matched
the live results. The [build manifest](build.sha256) identifies the
binaries, engine sources and measurement scripts.
