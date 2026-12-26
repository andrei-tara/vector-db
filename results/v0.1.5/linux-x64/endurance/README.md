# Historical v0.1.5 endurance comparison on Linux x86-64

Both workers completed 12 hours in [one attempt](state.json) on 24 December 2026 from 07:29 to 19:29 UTC. This run used separate physical cores, the 50,000-row DEEP fixture and 900-second checkpoint intervals. It is independent of the timed query trials. The v0.1.5 build was an unpublished development checkpoint.

| Build | CPU | Elapsed seconds | Final rows | Searches | Highest checkpoint peak RSS (KiB) | Partial bytes after restart |
|---|---:|---:|---:|---:|---:|---:|
| [v0.1.4](baseline.log) | 26 | 43,202.39 | 395,352 | 11,051,264 | 531,988 | [0](baseline-inspect.json) |
| [v0.1.5 development](candidate.log) | 27 | 43,202.60 | 395,424 | 11,053,568 | 514,364 | [0](candidate-inspect.json) |

Each worker reported five open file descriptors at all 47 intermediate checkpoints. Initial, checkpoint and final recall@10 stayed at 95.107% and 99.019%. Ordered ID digests agreed between the workers at each audit. Both ef 34 digests changed at the first refresh and then stayed stable. The ef 96 digests stayed constant. After completion, a separate process for each SDK reopened the entire log and checked row counts, checksums, appended IDs, tags and vector values.

The [endurance procedure](../../../../docs/paired-soak.md#paired-runs) inserts distant vectors. It exercises durable writes, refresh and process recovery under a paced workload. Use [the v0.1.7 near-neighbor trials](../../../v0.1.7/linux-x64/README.md#visibility-and-recovery) for write visibility and the [December 21 timings](../README.md) for throughput.
