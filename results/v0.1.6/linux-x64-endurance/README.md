# Published v0.1.4 and v0.1.6 endurance comparison on Linux x86-64

This [12-hour run](state.json) began at 22:10 UTC on 24 December 2026 and finished at 10:10 UTC on 25 December. It compares the two published versions independently of the [development comparison](../../v0.1.5/linux-x64/endurance/README.md). Both workers started with the same [DEEP fixture](../../v0.1.7/linux-x64/fixture.sha256) and ran continuously in a private core scheduling group with a 4 GiB total memory limit and no swap. The container exited successfully without restarting.

| Build | CPU | Elapsed seconds | Final rows | Searches | Highest checkpoint peak RSS (KiB) | Partial bytes after restart |
|---|---:|---:|---:|---:|---:|---:|
| [v0.1.4](baseline.log) (`575da59`) | 33 | 43,202.53 | 395,376 | 11,052,032 | 532,648 | [0](baseline-inspect.json) |
| [v0.1.6](candidate.log) (`e3809b3`) | 34 | 43,201.74 | 395,456 | 11,054,592 | 324,504 | [0](candidate-inspect.json) |

Each worker reported five open file descriptors at every intermediate checkpoint. The 49 audits per target included 47 intermediate checkpoints plus the initial and final checks. The workers returned the same ordered ID digests at each audit and achieved 95.107% and 99.019% recall@10 throughout. At ef 34 both ranked lists changed after the initial refresh and remained stable from then on. The ef 96 digest stayed constant.

Each process ran its own one-second schedule with two writers. Variations in checkpoint duration account for different numbers of completed ticks. Independent processes reopened the stores, matched the row counts and validated all frames, IDs, tags and appended payloads. Both files retained the initial 50,000-row prefix byte for byte.

The earlier [interrupted run](interrupted/README.md) contributed no time to this comparison. See the [paired procedure](../../../docs/paired-soak.md#paired-runs) for the workload and the [v0.1.7 comparison](../../v0.1.7/linux-x64/README.md#endurance) for the next version.
