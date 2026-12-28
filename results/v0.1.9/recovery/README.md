# Disk exhaustion and abrupt guest shutdown

The [fault records](recovery.jsonl) cover three independent trials per
scenario for both v0.1.8 and v0.1.9. All 24 passed. The [binary and
harness hashes](build.sha256) identify the engines from the [live
comparison](../linux-x64-live/build.sha256).

| Scenario | Verified outcome after recovery |
|---|---|
| Power cut after acknowledgement | All 8,448 acknowledged rows survived. |
| Power cut during a batch | The 256 acknowledged rows survived. The virtual device discarded at least 64 KiB of pending writes. |
| Disk exhaustion | The partial frame was repaired and missing IDs were retried after making space. |
| Disk exhaustion followed by power loss | A second boot found and repaired the partial frame. A third boot verified all 8,448 rows. |

Each final boot also rejected a duplicate ID and successfully appended
one more row. The tests use disposable ext4 guests with a 48 MiB virtual
disk that retains flushed writes across abrupt stops. They do not test
physical controllers. The host disk is never passed through to the guest.

Run `python3 tools/test_scale.py` to replay the checks. For a new run, use
the [two Linux builds](../../../docs/live-validation.md#run-the-comparison)
and [guest prerequisites](../../../docs/scale-validation.md#run-the-guest-tests-and-repeat-the-95-comparison).
Run only the driver on the host.

```sh
taskset -c 18-19 /usr/bin/python3 -Bu work/tools/vm_recovery.py 3 > recovery.jsonl
sha256sum {old,new}/libvector_db.so work/tools/{vm_recovery.py,guest_recovery.c} > build.sha256
```
