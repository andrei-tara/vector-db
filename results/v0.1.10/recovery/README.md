# Recovery with the incremental refresh candidate

The [24 guest trials](recovery.jsonl) passed. Both builds ran three
trials of each fault. The [engine digests](build.sha256) match the
[isolated benchmark binaries](../linux-x64-live/build.sha256) for
v0.1.9 and candidate `75578fa`.

| Fault | Verified outcome |
|---|---|
| Abrupt stop after the second acknowledgement | All 8,448 rows were available on reboot. |
| Abrupt stop with unflushed writes pending | All 256 acknowledged rows survived. The device discarded at least 64 KiB of pending writes. |
| Disk exhaustion | Recovery detected a partial frame, rejected a duplicate and completed the batch after space became available. |
| Disk exhaustion followed by abrupt shutdown | The next boot repaired the partial tail and completed the retry. A separate verification boot found all 8,448 rows. |

Every final boot rejected a duplicate ID, appended one additional row
and verified the resulting count with no incomplete tail. The test uses
48 MiB disposable ext4 guest disks backed by a virtual device that keeps
flushed writes across simulated power cuts. This covers the tested
software failure paths. Physical drive and controller behavior can differ.

## Reproduce

For saved evidence run `python3 -B tools/test_scale.py` from the checkout.
For a new run, prepare the [benchmark builds](../../../docs/refresh-validation.md)
and the [guest dependencies](../../../docs/scale-validation.md#run-the-guest-tests-and-repeat-the-95-comparison).
Set `VM_ROOT` to the extracted guest tools. Run the driver in the comparison
directory, separately from performance measurements.

```bash
mkdir recovery
sha256sum {old,new}/libvector_db.so work/tools/{vm_recovery.py,guest_recovery.c} > recovery/build.sha256
taskset -c 18-19 python3 -Bu work/tools/vm_recovery.py 3 > recovery/recovery.jsonl
sha256sum -c recovery/build.sha256
```
