"""Check saved scale evidence and exercise rejection paths on small synthetic samples."""
import hashlib
import itertools
import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import report_ef96 as sustained
    from . import report_live as live
    from . import report_mixed as mixed
    from .report_scale import (ARMS, READERS, TARGETS, TRIALS, engine_hashes, paired,
                               read_runs, report, verify_recovery)
else:
    import report_ef96 as sustained
    import report_live as live
    import report_mixed as mixed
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


class MixedEvidenceTest(unittest.TestCase):
    directory = Path(__file__).resolve().parents[1] / "results/v0.1.9/linux-x64-mixed"

    def setUp(self):
        self.rows = mixed.load(self.directory / "1m.jsonl")

    def test_full_replay(self):
        manifest = (self.directory / "evidence.sha256").read_text().splitlines()
        expected = {line.split()[1]: line.split()[0] for line in manifest}
        self.assertEqual(set(expected), {"1m.jsonl", "10m.jsonl", "repeat10.jsonl", "reopen.jsonl",
                                         "build.sha256", "wide.md", "sdk/sdk.sha256"})
        self.assertEqual(len(manifest), len(expected))
        for line in (self.directory / "sdk/sdk.sha256").read_text().splitlines():
            digest, name = line.split()
            self.assertEqual(hashlib.sha256((self.directory / "sdk" / name).read_bytes()).hexdigest(), digest)
        for name, digest in expected.items():
            self.assertEqual(hashlib.sha256((self.directory / name).read_bytes()).hexdigest(), digest)
        self.assertEqual(mixed.report(self.directory) + "\n", (self.directory / "report.md").read_text())

    def test_incomplete_or_invalid_trial(self):
        first = next(i for i, row in enumerate(self.rows) if row["event"] == "window")
        with self.assertRaises(ValueError):
            mixed.audit(1, self.rows[:-1])
        for changes in (dict(sync_us=[10]*6), dict(overlap=0), dict(added=0), dict(trial=11),
                        dict(qps=float("nan")), dict(queries=2047), dict(p99_us=0), dict(rows_s=1)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                bad = list(self.rows)
                bad[first] = {**bad[first], **changes}
                mixed.audit(1, bad)

    def test_isolation_and_recovery(self):
        for i, changes in [(0, dict(core_group=False)), (0, dict(quota_observed=[False])),
                           (-1, dict(swap=1)), (-1, dict(memory_hits=1)), (-1, dict(throttle_delta=[1])),
                           (-2, dict(log_sha256="1"*64)), (-3, dict(rows=1002048)),
                           (-5, dict(added=2048)), (1, dict(native="0"*64))]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                bad = list(self.rows)
                bad[i] = {**bad[i], **changes}
                mixed.audit(1, bad)

    def test_reopened_quality(self):
        ready = mixed.audit(1, self.rows)[0]
        scores = mixed.load(self.directory / "reopen.jsonl")[:6]
        for changes in (dict(strict=.94), dict(new_hits=0), dict(ranked="1"*64),
                        dict(rows=1000000), dict(ef=1), dict(truth="0"*64)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                mixed.rescore(1, ready, [{**scores[0], **changes}, *scores[1:]])


class LiveEvidenceTest(unittest.TestCase):
    directory = Path(__file__).resolve().parents[1] / "results/v0.1.9/linux-x64-live"

    def setUp(self):
        self.rows = live.load(self.directory / "1m.jsonl")
        self.libraries = engine_hashes(self.directory)

    def test_release_recovery(self):
        recovery = self.directory.parent / "recovery"
        files = (recovery / "build.sha256").read_text().splitlines()
        builds = {name: digest for digest, name in map(str.split, files)}
        self.assertEqual([builds[f"{arm}/libvector_db.so"] for arm in ARMS[:2]], self.libraries)
        self.assertEqual(verify_recovery(mixed.load(recovery / "recovery.jsonl")), 24)

    def test_live_replay(self):
        manifest = (self.directory / "evidence.sha256").read_text().splitlines()
        expected = {"1m.jsonl", "10m.jsonl", "reopen.jsonl", "build.sha256"}
        expected |= {f"aligned/{name}" for name in expected}
        expected.update(f"{prefix}-{i}.jsonl" for i in range(6) for prefix in ("repeat", "initial"))
        for line in manifest:
            digest, name = line.split()
            expected.remove(name)
            self.assertEqual(hashlib.sha256((self.directory / name).read_bytes()).hexdigest(), digest)
        self.assertFalse(expected)
        self.assertEqual(live.report(self.directory) + "\n", (self.directory / "report.md").read_text())

    def test_live_timing_and_limits(self):
        first = next(i for i, r in enumerate(self.rows) if r["event"] == "live")
        steady = next(i for i, r in enumerate(self.rows) if r["event"] == "steady")
        with self.assertRaises(ValueError):
            live.audit(1, self.rows[:-1], self.libraries)
        for idx, changes in [(first, dict(offset_ms=0)), (first, dict(offset_ms=100000)),
                             (first, dict(ack_before_visible=not self.rows[first]["ack_before_visible"])),
                             (first, dict(probe_visible_ms=0.01)), (first, dict(writer_ms=float("inf"))),
                             (first+1, dict(added=0)), (steady, dict(trial=4)), (steady, dict(queries=1)),
                             (steady, dict(qps=float("nan"))), (2, dict(native=self.libraries[0])),
                             (-1, dict(swap=1)), (-2, dict(log_sha256="0"*64))]:
            with self.subTest(idx=idx, changes=changes), self.assertRaises(ValueError):
                rows = list(self.rows)
                rows[idx] = {**rows[idx], **changes}
                live.audit(1, rows, self.libraries)

    def test_post_refresh_ranking(self):
        index = next(i for i, r in enumerate(self.rows) if r["event"] == "audit" and r["arm"] == "new")
        row = self.rows[index]
        for changes in (dict(ef=1), dict(strict=.949), dict(digest="0"*64)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                bad = list(self.rows)
                bad[index] = {**row, "audit": {"95": {**row["audit"]["95"], **changes}}}
                live.audit(1, bad, self.libraries)


class IncrementalRefreshTest(unittest.TestCase):
    baseline = "v0.1.9"
    extra_evidence = ()
    directory = Path(__file__).resolve().parents[1] / "results/v0.1.10/linux-x64-live"

    def test_evidence(self):
        expected = {"1m.jsonl", "10m.jsonl", "focus.jsonl", "build.sha256", "reopen.jsonl",
                    *(f"repeat-{i}.jsonl" for i in range(6))}
        expected.update(self.extra_evidence)
        for directory, names in [(self.directory, expected),
                                 (self.directory.parent / "recovery", {"recovery.jsonl", "build.sha256"})]:
            for line in (directory / "evidence.sha256").read_text().splitlines():
                digest, name = line.split()
                names.remove(name)
                self.assertEqual(hashlib.sha256((directory / name).read_bytes()).hexdigest(), digest)
            self.assertFalse(names)
        self.assertEqual(live.report(self.directory, baseline_tag=self.baseline) + "\n",
                         (self.directory / "report.md").read_text())

    def test_same_builds_survive_guest_faults(self):
        recovery = self.directory.parent / "recovery"
        files = (recovery / "build.sha256").read_text().splitlines()
        builds = {name: digest for digest, name in map(str.split, files)}
        self.assertEqual([builds[f"{arm}/libvector_db.so"] for arm in ARMS[:2]], engine_hashes(self.directory))
        self.assertEqual(verify_recovery(mixed.load(recovery / "recovery.jsonl")), 24)

    def test_affinity_and_memory_samples(self):
        rows = live.load(self.directory / "1m.jsonl")
        libraries = engine_hashes(self.directory)
        first, second = [i for i, r in enumerate(rows) if r["event"] == "live" and r["arm"] == "new"][:2]
        for index, changes in [(2, dict(controllers=rows[0]["cpus"][-1:])),
                               (2, dict(initial_rss_peak=0)),
                               (first, dict(peak_rss_bytes=None)),
                               (first, dict(peak_rss_bytes=97 << 30)),
                               (second, dict(peak_rss_bytes=rows[first]["peak_rss_bytes"]-1))]:
            with self.subTest(index=index, changes=changes), self.assertRaises(ValueError):
                bad = rows.copy()
                bad[index] = {**rows[index], **changes}
                live.audit(1, bad, libraries, dual=True)


class ShortlistRefreshTest(IncrementalRefreshTest):
    baseline = "v0.1.10"
    extra_evidence = tuple(f"latency-{i}.jsonl" for i in range(12))
    directory = IncrementalRefreshTest.directory.parents[1] / "v0.1.11/linux-x64-live"

    def test_latency_rejects_incomplete_or_misordered_runs(self):
        records = live.load(self.directory / "latency-0.jsonl")
        libraries = engine_hashes(self.directory)
        for bad, trial in [(records[:-1], 0), (records, 1), (records, 12)]:
            with self.assertRaises(ValueError):
                live.audit(1, bad, libraries, repeat=trial, dual=True, focus=True)

    def test_sustained_evidence(self):
        d = self.directory.parent / "linux-x64-sdk"
        expected = {f"{tag}-{order}.jsonl" for tag in ("current", "prior")
                    for order in ("forward", "reverse")}
        expected.update(("mixed.jsonl", "sustained.jsonl", "batch.json", "extended/batch.json",
                         "extended/java.jsonl", "extended/node.jsonl"))
        for line in (d / "evidence.sha256").read_text().splitlines():
            digest, name = line.split()
            expected.remove(name)
            self.assertEqual(hashlib.sha256((d / name).read_bytes()).hexdigest(), digest)
        self.assertFalse(expected)
        self.assertEqual(sustained.report(d) + "\n", (d / "ef96.md").read_text())
        reference = mixed.load(d / "current-forward.jsonl")[0]
        for name in ("mixed.jsonl", "sustained.jsonl"):
            header = mixed.load(d / name)[0]
            for key in ("engines", "audit", "private_core_group"):
                self.assertEqual(header[key], reference[key])
            mixed.verify_cores(header["cores"], header["siblings"])

    def test_sustained_wrong_build_and_workload(self):
        d = self.directory.parent / "linux-x64-sdk"
        header, *rows = mixed.load(d / "current-forward.jsonl")
        for overrides in ({"engines": header["engines"][::-1]}, {"private_core_group": False},
                          {"siblings": ["0-31", "0-31"]}):
            with self.assertRaises(ValueError):
                sustained.series([dict(header, **overrides), *rows], header["engines"],
                                 header["cores"], header["audit"])
        for override in ({"ef": 34}, {"mode": "warm"}, {"round": 1},
                         {"candidate": dict(rows[0]["candidate"], inserts=0)}):
            with self.assertRaises(ValueError):
                sustained.series([header, dict(rows[0], **override), *rows[1:]], header["engines"],
                                 header["cores"], header["audit"])


if __name__ == "__main__":
    unittest.main()
