# v0.1.8 development baseline on nest1

26 December 2026 · Linux x86-64 · [Full report](report.md) · [Reproduction steps](../../../docs/scale-validation.md) · [Host and versions](host.txt)

With eight Python readers on 10M vectors and a 99% recall@10 target,
the development build handled **2,697 queries/s at 4.09 ms p95**. Faiss
handled 1,167 queries/s at 8.87 ms p95. Both achieved about 99.49% recall.
The development build scaled 6.98× from one to eight readers at this setting.
Its p95 rose from 3.67 ms to 4.09 ms.

## Eight readers

The table shows median aggregate queries per second over 12 rounds. Actual
recall is shown for each engine. Both Vector DB builds returned identical
ranked IDs for all evaluation queries.

| Rows | Target | Vector DB recall | Faiss recall | v0.1.7 | Development | Faiss 1.16.1 |
|---|---:|---:|---:|---:|---:|---:|
| 1M | 95% | 95.610% | 95.684% | 43,060 | 41,739 | 29,078 |
| 1M | 99% | 99.390% | 99.307% | 10,892 | 10,706 | 8,590 |
| 10M | 95% | 95.732% | 95.356% | 15,831 | 15,688 | 8,307 |
| 10M | 99% | 99.487% | 99.492% | 2,731 | 2,697 | 1,167 |

The starting revision `4fb1d672bc02ec358fddd3aaa33483a322b95d86` and
v0.1.7 (`b7c8463d88a066758bd4dffdae02ee6a02e4f483`) produced byte-identical
native engines. This is an A/A comparison before any v0.1.8 optimizations.
The Python wrapper source also matches. The compiled extensions have distinct
build paths. All 12 paired throughput intervals include zero. Treat the spread
as measurement variation. Use a fresh paired run to assess future changes.

## Workload and isolation

- The [1M](1m.jsonl) and [10M](10m.jsonl) runs use the first 1M or 10M
  96-dimensional DEEP float32 vectors, squared L2 and top 10. Each engine
  checked stored vectors against the source. Vector DB stored IDs starting at
  one, and Faiss positions were converted to the same convention for scoring.
- Vector DB and Faiss use independent HNSW graphs with M = 12 and
  efConstruction = 96. Both Vector DB builds reuse the same graph with the
  reordered layout. The 1M indexes were built on nest1, serially for Vector DB
  and with four threads for Faiss. The 10M test reused the earlier
  [independent graphs](../../../docs/performance.md#independently-built-graphs),
  built serially for Vector DB and with six threads for Faiss 1.13.2. The
  search runtime was Faiss CPU 1.16.1 at both sizes.
- Each process ran the public Python single-query API. Each Vector DB lane
  held a separate read session on the same database. Faiss lanes shared a
  read-only index with one OpenMP thread per lane. Searches include Python
  overhead and result construction. These warm, closed-loop windows exclude
  index building, opening, calibration, validation and writes.
- The driver pinned one, four or eight lanes to the first CPUs of 24–31 on
  distinct physical cores. It verified affinity and a private Linux core
  scheduling cookie in each lane. Jobs used a cgroup with an 8 GiB minimum,
  64 GiB maximum and swap disabled. These controls still allow shared host
  load, caches and memory bandwidth to affect timing. The [report](report.md)
  includes CPU pressure and cgroup memory peaks.
- Only one engine was timed at once. Each window split 2,048 shuffled queries
  across readers and used elapsed time from the earliest reader start to
  the latest finish. Latency measures individual calls. Two warm-up rounds
  were excluded. The first also checked all concurrent rankings. Twelve timed
  rounds used all six engine orders twice for every reader count and target.
  The two main runs total 432 windows and 884,736 timed queries.
- The 1M index build finished on another core near the start of the 10M
  single-reader measurements. The [additional 10M control](control10.jsonl)
  repeated the 95% comparison across all reader counts after preparation,
  guest tests and file hashing ended. Its results are reported separately. Development
  throughput changed from 2,116 to 2,305 QPS for one reader and from
  15,688 to 15,928 for eight. All engines ran faster in the one-reader
  repeat. Host load and the smaller set of calibrated sessions can affect
  this comparison.

## Recall and the failed pilot

The [first 10M attempt](pilot.json) stopped before timing. Both Vector DB
builds selected ef = 821 at a 99.25% calibration floor but reached 98.979%
on the pilot holdout. We increased the calibration margins for all engines
and used a fresh evaluation set at both sizes.

The [reference generator](../../../tools/scale_truth.py) permutes 10,000
public queries with NumPy seed 20261226. The pilot used positions 0–2047
and 2048–4095. The final calibration set takes even positions 0–4094.
Evaluation uses positions 4096–6143, disjoint from calibration and the entire
pilot. The 1M reference uses a tiled float64 exhaustive search. At 10M,
the generator checked all supplied top-100 distances for the selected queries
against the vectors and re-sorted by float64 distance.

Ties at rank ten can give multiple valid answers. Recall credits unique
neighbors within 1e-12 of the tenth squared distance or closer. The report
also gives strict overlap with the chosen ten reference IDs. Each engine
used binary search over ef, requiring both measures to reach 95.6% or 99.35%
on calibration and verifying the preceding ef was below that floor. Both
held-out measures had to meet the requested target before timing. Comparisons
are at common minimum recall levels. Actual recall differs slightly.

## Recovery

[All 24 cases](recovery.jsonl) passed across 54 boots on the two builds.
We ran each scenario three times per build with the C SDK. Every run began
with a successfully acknowledged batch of 256 rows. A second batch requested
8,192 rows. All 256 initially acknowledged rows survived each fault.

| Fault | Observed after reopening |
|---|---|
| Cut immediately after the second acknowledgement | All 8,448 rows survived. |
| Cut during the second batch before acknowledgement | The block device discarded 3,280,896 pending bytes. The original 256 rows survived. |
| Exhaust space on the guest disk | The append reported ENOSPC. After freeing space, the database held 266 complete rows and an 80-byte partial frame. |
| Persist the failed append, then cut power before repair | A fresh guest saw the same 266 complete rows and 80-byte tail. A further reboot verified the repaired log. |

**A failed batch can leave complete records.** The probe reconciled IDs after
freeing space, checked duplicate rejection and retried only the 8,182 missing
rows. The writer repaired the partial frame. A subsequent boot verified all
8,448 rows. Each final boot checked the IDs, tags, vector contents, exact
lookup of the last vector, duplicate rejection and a new successful append.
Applications should [reconcile uncertain writes](../../../docs/sdk.md) before retry.

The [driver](../../../tools/vm_recovery.py) used QEMU/KVM with no network or
host mount, a private 48 MiB ext4 disk in ordered mode, and a local NBD
writeback model. The backend advances durable state on FLUSH or FUA.
Each cut killed only the VM, discarded volatile storage and started a new
guest from durable bytes. In the combined test the [probe](../../../tools/guest_recovery.c)
explicitly synced the failed prefix and tail to exercise the persisted
partial-record case. A 512 MiB pilot failed during guest startup. All
measured boots used 1,536 MiB. This tests guest filesystem and engine
recovery. Physical power interruption, controllers that ignore flushes,
sector tears, other filesystems and other operating systems remain untested.

## Evidence

[Input hashes](inputs.sha256) · [Benchmark code and binaries](tools.sha256) ·
[Python package hashes](bindings.sha256) · [Raw result hashes](evidence.sha256) ·
[CTest](ctest.log) · [Reference checks](finaltruth.log) ·
[1M database](prep-vdb1.log) · [1M Faiss](prep-faiss1.log) ·
[10M database](prep-vdb10.log)

The raw files use `old` for v0.1.7 and `new` for the development build.
The evidence manifest uses the filenames in this directory. The other
manifests use paths relative to the comparison directory on nest1.
