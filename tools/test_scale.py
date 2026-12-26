"""Check saved scale evidence and exercise rejection paths on small synthetic samples."""
import hashlib
import itertools
import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from .report_scale import (ARMS, READERS, TARGETS, TRIALS, engine_hashes, paired,
                               read_runs, report, verify_recovery)
else:
    from report_scale import (ARMS, READERS, TARGETS, TRIALS, engine_hashes, paired,
                              read_runs, report, verify_recovery)


def samples():
    rows = [dict(event="start", size=1, cpus=list(range(8)), siblings=[str(i) for i in range(8)],
                 private_core_group=True,
                 limits={"memory.min": str(8 << 30), "memory.max": str(64 << 30),
                         "memory.swap.max": "0"})]
    for arm in ARMS:
        settings = {}
        scores = {}
        for i, t in enumerate(TARGETS):
            ef = 64 * (i+1)
            settings[str(t)] = dict(ef=ef, previous=t/100-.001, floor={95: .956, 99: .9935}[t],
                                    train=t/100+.01, recall=t/100, strict=t/100, digest="a"*64)
            scores[str(ef)] = t/100+.01
            scores[str(ef-1)] = t/100-.001
        rows.append(dict(arm=arm, event="calibrated", size=1, settings=settings, scores=scores,
                         version="baseline"))
    orders = list(itertools.permutations(ARMS))
    for n, t, trial in itertools.product(READERS, TARGETS, range(-2, TRIALS)):
        for arm in orders[trial % len(orders)]:
            rows.append(dict(event="window", arm=arm, readers=n, target=t, trial=trial, size=1,
                             pressure=.02, qps=1000, p50_us=1, p95_us=2, p99_us=3))
    rows.append(dict(event="complete", size=1, snapshot=dict(throttled=0, maximum=0, swap=0)))
    return rows


def cases():
    def boot(*events):
        return dict(scenario="recover", writes=3, flushes=1, pending_bytes=0, events=["GUEST_MOUNTED", *events])

    rows = []
    for arm, trial, kind in itertools.product(ARMS[:2], range(3), ("during", "after", "space", "full")):
        n = 256 if kind == "during" else 8448
        fault = boot("ACK 256")
        fault["scenario"] = kind
        repair = None
        if kind == "during":
            fault["pending_bytes"] = 131072
            fault["events"].extend(["ARM", "CUT_PENDING"])
        elif kind == "after":
            fault["events"].append("ACK 8448")
        else:
            fault["events"].extend(["ENOSPC free=0", "No space left on device"])
            if kind == "full":
                fault["events"].append("CUT_FULL")
                repair = boot("VERIFIED rows=266 tail=80", "Vector ID already exists.",
                              "VERIFIED rows=8448 tail=0", "REPAIRED")
                repair["scenario"] = "resume"
            else:
                fault["events"].extend(["VERIFIED rows=266 tail=80", "Vector ID already exists.",
                                        "VERIFIED rows=8448 tail=0", "SPACE_OK"])
        replay = boot(f"VERIFIED rows={n} tail=0", "Vector ID already exists.",
                      f"VERIFIED rows={n+1} tail=0", "RECOVERED")
        rows.append(dict(arm=arm, trial=trial, fault=fault, repair=repair, recovery=replay))
    return rows


class ReportTest(unittest.TestCase):
    def read(self, rows, **options):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "1m.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
            return read_runs(path, 1, **options)

    def check_evidence(self, directory, optimized):
        files = {}
        for line in (directory / "evidence.sha256").read_text().splitlines():
            digest, filename = line.split()
            files[filename] = digest
        control = "repeat1.jsonl" if optimized else "control10.jsonl"
        self.assertEqual(set(files), {"1m.jsonl", "10m.jsonl", control, "recovery.jsonl"})
        for filename, digest in files.items():
            data = (directory / filename).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
        self.assertEqual(report(directory, optimized=optimized),
                         (directory / "report.md").read_text(encoding="utf-8"))

    def test_core_isolation_evidence(self):
        rows = samples()
        rows[0]["private_core_group"] = False
        with self.assertRaisesRegex(ValueError, "CPU group"):
            self.read(rows)
        del rows[0]["private_core_group"]
        with self.assertRaisesRegex(ValueError, "CPU group"):
            self.read(rows)
        rows[0]["cookie"] = 3
        self.read(rows)

    def test_saved_evidence(self):
        root = Path(__file__).resolve().parents[1] / "results/v0.1.8"
        self.check_evidence(root / "linux-x64", False)
        self.check_evidence(root / "linux-x64-search", True)
        for size in (1, 10):
            baseline = read_runs(root / "linux-x64", size)[0]
            libs = engine_hashes(root / "linux-x64-search")
            optimized = read_runs(root / "linux-x64-search", size, libraries=libs)[0]
            self.assertEqual(baseline[0], optimized[0])
            self.assertEqual(baseline[2], optimized[2])

    def test_candidate_must_match_build_and_calibration(self):
        rows = samples()
        rows[2]["version"] = "candidate"
        libs = ["baseline", "candidate"]
        self.read(rows, libraries=libs)
        with self.assertRaises(ValueError):
            self.read(rows)
        with self.assertRaises(ValueError):
            self.read(rows, libraries=libs[::-1])
        rows[2]["scores"]["500"] = .999
        with self.assertRaises(ValueError):
            self.read(rows, libraries=libs)

    def test_candidate_must_use_distinct_packaged_libraries(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            for new, packaged in (("a", "a"), ("b", "a")):
                (path / "build.sha256").write_text(
                    f"{'a'*64}  old/libvector_db.so\n{'a'*64}  old/python/vector_db/libvector_db.so.1\n"
                    f"{new*64}  new/libvector_db.so\n{packaged*64}  new/python/vector_db/libvector_db.so.1\n")
                with self.assertRaises(ValueError):
                    engine_hashes(path)

    def test_reject_overlapping_physical_cores(self):
        rows = samples()
        rows[0]["siblings"][1] = "0-1"
        with self.assertRaises(ValueError):
            self.read(rows)

    def test_filters_warmup_and_orders(self):
        rows = samples()
        self.assertEqual(len(self.read(rows)[1]), 216)
        rows[4], rows[5] = rows[5], rows[4]
        with self.assertRaises(ValueError):
            self.read(rows)

    def test_partial_run(self):
        rows = samples()
        with self.assertRaises(ValueError):
            self.read(rows[:-1])
        del rows[5]
        with self.assertRaises(ValueError):
            self.read(rows)

    def test_rankings_and_recall(self):
        rows = samples()
        rows[2]["settings"]["99"]["digest"] = "b"*64
        with self.assertRaises(ValueError):
            self.read(rows)
        for metric in ("recall", "strict"):
            rows = samples()
            rows[3]["settings"]["99"][metric] = .989
            with self.assertRaises(ValueError):
                self.read(rows)

    def test_reject_invalid_metrics_and_limits(self):
        for key, bad in (("p99_us", 1), ("qps", float("nan")), ("pressure", -1)):
            rows = samples()
            rows[20][key] = bad
            with self.assertRaises(ValueError):
                self.read(rows)
        rows = samples()
        rows[-1]["snapshot"]["throttled"] = 1
        with self.assertRaises(ValueError):
            self.read(rows)

    def test_paired_estimate(self):
        self.assertEqual(paired([2, 4, 6], [1, 2, 3]), "+100.00% [+100.00, +100.00]")

    def test_complete_fault_matrix(self):
        data = cases()
        self.assertEqual(verify_recovery(data), 24)
        with self.assertRaises(ValueError):
            verify_recovery(data[:-1])

    def test_uncommitted_cut_requires_pending_io(self):
        data = cases()
        data[0]["fault"]["pending_bytes"] = 0
        with self.assertRaises(ValueError):
            verify_recovery(data)

    def test_corrupt_acknowledgement(self):
        data = cases()
        data[1]["recovery"]["events"][1] = "VERIFIED rows=8447 tail=0"
        with self.assertRaises(ValueError):
            verify_recovery(data)

    def test_reject_unexercised_disk_failure(self):
        for event in ("ENOSPC free=0", "Vector ID already exists.", "SPACE_OK"):
            data = cases()
            data[2]["fault"]["events"].remove(event)
            with self.assertRaises(ValueError):
                verify_recovery(data)

    def test_no_extra_replay_records(self):
        data = cases()
        data[0]["recovery"]["events"].insert(1, "VERIFIED rows=257 tail=80")
        with self.assertRaises(ValueError):
            verify_recovery(data)

    def test_full_disk_reboot_must_exercise_tail_repair(self):
        data = cases()
        data[3]["repair"]["events"][1] = "VERIFIED rows=266 tail=0"
        with self.assertRaises(ValueError):
            verify_recovery(data)


if __name__ == "__main__":
    unittest.main()
