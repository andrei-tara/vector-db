# Recovery checks for the search candidate

The [guest log](recovery.jsonl) covers v0.1.10 and `78138df`. Each build
ran three trials of four scenarios, using the [same binaries](build.sha256)
as the [DEEP benchmarks](../linux-x64-live/build.sha256). The disposable
ext4 guests retain flushed blocks and can discard pending writes on a
simulated power cut. These checks exercise software recovery. Physical
drives and controllers can behave differently.

| Scenario | Required result |
|---|---|
| Power cut after the second acknowledgement | All 8,448 rows survive the next boot. |
| Power cut with at least 64 KiB pending | All 256 acknowledged rows survive after pending writes are discarded. |
| Disk exhaustion | Detect the partial tail, reject a duplicate ID and retry after space becomes available. |
| Disk exhaustion and power cut | Repair the partial tail on the next boot, finish the retry and recover all 8,448 rows on a separate boot. |

Every verification boot checks the row count and the absence of a partial
tail, rejects a duplicate ID and appends another row. Run
`python3 -B tools/test_scale.py` from the repository to verify all 24
trials and compare the engine digests with the performance run.

## Reproduce

Prepare the [comparison directory](../../../docs/refresh-validation.md)
and [guest tools](../../../docs/scale-validation.md#run-the-guest-tests-and-repeat-the-95-comparison).
Set `VM_ROOT` to the extracted guest tools. Keep guest tests separate
from timed search work.

```bash
mkdir recovery
sha256sum {old,new}/libvector_db.so work/tools/{vm_recovery.py,guest_recovery.c} > recovery/build.sha256
taskset -c 18-19 python3 -Bu work/tools/vm_recovery.py 3 > recovery/recovery.jsonl
sha256sum -c recovery/build.sha256
```
