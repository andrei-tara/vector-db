# Vector DB 0.1.7 on Linux x86-64

24–25 December 2026 · Baseline `e3809b3327cfe0b9afe233b791f52a9462cba2a3` (v0.1.6) · Candidate `7ca16189a6e6551ed841072a7819ba6f529380cb` · Faiss CPU 1.16.1

[Raw-data report](report.md) · [Regression checks](checks.md) · [Reproduction steps](../../../docs/paired-soak.md#reproduce-the-v017-comparison-on-linux-x64) · [Original fixture hashes](fixture.sha256) · [Held-out hashes](heldout-fixture.log)

## Main comparison

Single-query Python API throughput in queries per second. Each row contains 120 timed rounds after warm-up. SDK recall was identical between versions. Exact IDs and squared distances returned by the two SDKs matched for every query in each preflight. The change column uses the median of paired ratios. Each QPS column is the median of that build's samples, so dividing the columns can give a different change.

| Queries | Target | SDK recall | Faiss recall | v0.1.6 | v0.1.7 | Faiss | Paired change and 95% interval |
|---|---:|---:|---:|---:|---:|---:|---:|
| Held-out | 95% | 95.044% | 95.142% | 29,422 | 29,509 | 17,067 | +1.37% (+0.00 to +2.71%) |
| Held-out | 99% | 99.263% | 99.067% | 13,123 | 13,182 | 8,371 | +1.03% (−2.33 to +3.55%) |
| Original | 95% | 95.107% | 95.142% | 29,888 | 30,375 | 17,842 | +0.91% (−1.43 to +3.03%) |
| Original | 99% | 99.019% | 99.004% | 13,777 | 14,361 | 9,087 | +3.74% (+0.58 to +6.22%) |

The original fixture uses the historical 50,000 DEEP base vectors and 2,048 queries. Vector DB used ef 34/96 and Faiss used 36/89. For the held-out trial, both engines selected their settings using only the original queries. The calibration floors were 95.3% and 99.15%. Vector DB chose 35/108 and Faiss 37/98. We then timed a disjoint set of 2,048 queries with its own float64 reference. Each engine used its public Python result type. The comparison covers search on an existing index. Faiss did not participate in the durable write tests.

The [initial 30 rounds](faiss.jsonl) showed a −3.59% paired change on the original 99% trial (−9.13 to +4.24%). We repeated both query sets independently with 120 rounds. Across all 150 paired ratios the original results were +1.34% and +1.93%, and held-out results were +1.52% and +0.66%. The report preserves both runs separately. Several intervals span zero. In particular the 120-round held-out 99% interval still allows a small regression. Host load varied between runs. Compare arms within a run.

## Durable writes and readers

| Paired metric | 95.107% recall | 99.019% recall |
|---|---:|---:|
| Python warm QPS, 96 pairs | +2.80% | +0.72% |
| Python mixed QPS, 96 pairs | +0.31% | +2.49% |
| Mixed writer batches per second, estimated | +0.14% | +0.10% |
| Python mixed p95 time | −1.00% | −3.78% |
| Python sustained mixed QPS, 12 pairs of at least five seconds | +1.75% | +2.07% |
| Java p95 time, 240 pairs | −1.19% | −0.83% |
| Node.js p95 time, 240 pairs | −2.17% | −2.17% |

A preliminary implementation (`3f07c4a`) had a [2.60% short mixed throughput loss](preliminary/checks.md) at 95% recall. Replaying the [first samples](preliminary/mixed.jsonl) with `--historical` rejects that build. The current build passes all 39 metrics with `--release`, which also requires the extended Node and equal-input write results. We adjusted HNSW visit marks for smaller indexes and prefetched 96-dimensional upper-layer neighbors on x86. All main comparisons were repeated from the candidate commit. Use the tools in this checkout for the extended controls and release checks. No sync was removed. The 95% mixed result is compatible with a small loss or gain (−0.94 to +2.59%). At 99% the corresponding interval was +0.82% to +4.03%.

The [equal-input trial](extended/batch.json) used 240 pairs per format, 512 rows and one file sync per batch. Python row time changed −1.46%, Node.js row time −0.50% and Node.js flat-buffer time −0.37%. The historical [48-pair flat trial](batch.json) compares rows on the baseline with flat buffers on the candidate. It cannot establish a version-to-version improvement for identical inputs. All paired writers verified their resulting logs.

## Visibility and recovery

The mixed tests query a frozen snapshot with distant concurrent inserts. The [visibility test](../../../tools/clients/visibility.py) instead appends 64 near neighbors in eight batches and refreshes a second reader under query load. The original reader stays pinned. Each run reopens 50,064 rows and recomputes the exact top tens. Both builds returned all 64 acknowledged IDs and met the refreshed recall targets of 95.190% and 99.019% in the initial tests. The isolated samples are in [baseline](visibility-old.log) and [candidate](visibility-new.log).

The [12 paired refresh trials](extended/visibility.jsonl) alternate build order. At 95% and 99% targets, the median time from a synced eight-row batch to finding all eight IDs changed −0.90% and +0.86%. First-pass search p95 moved +5.09% (−9.55 to +12.36%) and −4.65% (−11.99 to +6.39%). Those intervals leave uncertainty about latency immediately after refresh.

Four independent worker launches measured steady-state search on the refreshed 50,064-row snapshot. Each trial included four warm-ups and 96 timed pairs per target. Launch order and the first timed build reversed on alternate runs. At 99% the first trial showed a 2.29% throughput drop. Across all 384 pairs per target, throughput changed +0.55% (−0.48 to +1.85%) at 95% and −0.36% (−2.11 to +0.92%) at 99%. Corresponding p95 times changed −0.94% and −0.45%. The 99% interval still allows a small loss. See the CPU 31 logs for [visibility](extended_visibility.log), the [first trial](post_refresh.log) and [three repeats](post_repeat.log).

## Selective tag latency

In a [separate isolated run](rare.log) we appended four distant rows with a unique tag to a fresh 50,000-row copy. Each mode ran 40 warm-ups followed by 2,048 top-three queries in rotating order. We checked every returned ID. The [timings](extended/rare-tags.jsonl) show the cost of searching twice when the filter always underfills.

| Mode | Hits per query | Median µs | p95 µs | p99 µs |
|---|---:|---:|---:|---:|
| Exact | 3 | 27.70 | 33.75 | 40.60 |
| HNSW ef 34 | 0 | 20.36 | 46.38 | 54.84 |
| HNSW ef 34 with fallback | 3 | 43.93 | 70.37 | 80.15 |
| HNSW ef 96 | 0 | 53.07 | 95.97 | 115.29 |
| HNSW ef 96 with fallback | 3 | 80.24 | 131.50 | 147.65 |

For this tag, exact search was the fastest option that filled all three slots. The result depends on selectivity and data distribution. The default approximate path remains unchanged.

## Endurance

Both versions completed a [continuous 12-hour run](endurance/state.json) from 22:10 UTC on 24 December 2026 to 10:10 UTC on 25 December. The two workers shared a 4 GiB memory limit with swap disabled and used separate physical cores in a private core scheduling group. Their container exited successfully with no restart. A separate group ran the [historical v0.1.4 versus v0.1.6 comparison](../../v0.1.6/linux-x64-endurance/README.md).

| Build | CPU | Elapsed seconds | Final rows | Searches | Highest checkpoint peak RSS (KiB) | Partial bytes after restart |
|---|---:|---:|---:|---:|---:|---:|
| [v0.1.6](endurance/baseline.log) | 29 | 43,201.98 | 395,440 | 11,054,080 | 328,668 | [0](endurance/baseline-inspect.json) |
| [v0.1.7](endurance/candidate.log) | 30 | 43,201.98 | 395,440 | 11,054,080 | 321,144 | [0](endurance/candidate-inspect.json) |

Each version appended 345,440 distant vectors via two writers. Both workers reported five file descriptors at all 47 intermediate checkpoints. With the initial and final checks included, the 49 audits per target all returned 95.107% and 99.019% recall@10, with identical ranked ID digests across versions. At ef 34 both digests changed after the first refresh and then stayed stable. At ef 96 the digest stayed constant. The test also checked recovery from abrupt process exit with a partial next frame at startup and each intermediate checkpoint.

Independent processes reopened both databases, checked frame integrity and confirmed every ID, tag and appended vector. The first 50,000 rows and header matched the starting file byte for byte. For an order-independent comparison of the concurrent writes, we hashed that prefix followed by the raw appended 400-byte frames sorted by ID. Both SHA-256 digests were `601e004f5c81a5acda8e4a1b6caa753fdb18dd4a11e9006ff1e9d305b6b1704b`.

The [interrupted comparison](endurance/interrupted/README.md) completed six hours of checkpoints before the host services stopped. Both stores reopened with 224,736 rows and no partial bytes. The earlier preliminary stores reopened with 56,488 complete rows and zero trailing bytes. Neither earlier trial contributed any time to the final result. This test covers process interruption and recovery. Physical power loss remains untested.

## Isolation and interpretation

- Physical Intel Core i9-10980XE on Linux x86-64. Both Release builds used GCC 15.2.0 and the same build options. The Linux shared library from a clean build after the test edits matched the measured binary byte for byte. The comparison used CPython 3.12.12, Node.js 24.16.0 and OpenJDK 21 with JNA 5.14.0.
- Each timed comparison used a private core scheduling group, a single allowed CPU, one OpenMP/BLAS thread, 2 GiB cgroup memory minimum and maximum and no swap. Main runs used CPU 32 (sibling 14). The original held-out and visibility controls used CPU 31 (sibling 13). Endurance workers used CPUs 29 and 30. Other host activity was possible.
- The [main](paired.log), [language](run_clients.log), [Faiss](extras.log), [held-out](heldout.log), [Java](extended_java.log), [Node](extended_node.log), [batch](extended_batch.log) and [precision](precision.log) scopes passed their resource checks. Inspect the logs for cgroup counters. All single and batch Faiss measures compare API throughput. Batch throughput counts queries.
- Confidence intervals are percentile bootstraps of within-round ratios, using 10,000 resamples. The combined 150-pair summary is descriptive because it combines two runs on the same host. It cannot establish zero regression on other machines.
