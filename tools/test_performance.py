"""Exercise the performance gate without timing the test machine."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from .benchmark_sdk import sdk_name, verify_linux_engine
    from .bench_wide import assess, PAIRS
    from .check_performance import check, regression
else:
    from benchmark_sdk import sdk_name, verify_linux_engine
    from bench_wide import assess, PAIRS
    from check_performance import check, regression


class BenchmarkSdkTest(unittest.TestCase):
    def test_loaded_engine_matches_package(self):
        with TemporaryDirectory() as tmp:
            maps = Path(tmp) / 'maps'
            files = []
            for name in ('build tree', 'sdk', 'other'):
                directory = Path(tmp) / name
                directory.mkdir()
                lib = directory / 'libvector_db.so.1'
                lib.write_bytes(b'wrong' if name == 'other' else b'expected')
                files.append(lib)
            actual, package, other = files
            def entry(path):
                return f'1000-2000 r-xp 0 00:00 1 {path}\n'

            maps.write_text(entry(actual) * 2)
            self.assertEqual(len(verify_linux_engine(package, maps)), 64)
            for contents in ('', entry(other), entry(actual) + entry(other)):
                maps.write_text(contents)
                with self.assertRaises(RuntimeError):
                    verify_linux_engine(package, maps)

    def test_historical_and_current_builds(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / 'vector_db_previous'
            old.mkdir()
            (old / '__init__.py').touch()
            with self.assertRaises(ValueError):
                sdk_name(root)
            (old / '_native.abi3.so').touch()
            self.assertEqual(sdk_name(root), old.name)
            current = root / 'vector_db'
            current.mkdir()
            (current / '__init__.py').touch()
            self.assertEqual(sdk_name(root), current.name)


class WideTest(unittest.TestCase):
    def test_paired_search(self):
        audit = ["0"*64, .995]
        rows = [([100, 5, 8], [100, 5, 8])] * PAIRS
        with redirect_stdout(io.StringIO()):
            self.assertFalse(assess([audit, audit], rows))
            for metric in ([75, 5, 8], [100, 6, 8], [100, 5, 11]):
                self.assertTrue(assess([audit, audit], [([100, 5, 8], metric)] * PAIRS))
            for audits, data in (([audit, ["f"*64, .995]], rows), ([["0"*64, .98]]*2, rows),
                                 ([audit, audit], rows[:-1])):
                with self.assertRaises(ValueError):
                    assess(audits, data)


class PerformanceTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        src = Path(__file__).resolve().parents[1] / 'results/v0.1.4/linux-x64'
        self.batch = json.loads((src / 'batch.json').read_text())
        self.audit, *self.rows = map(json.loads, (src / 'mixed.jsonl').read_text().splitlines())

    def failed(self):
        (self.path / 'batch.json').write_text(json.dumps(self.batch))
        (self.path / 'mixed.jsonl').write_text('\n'.join(map(json.dumps, [self.audit, *self.rows])))
        with redirect_stdout(io.StringIO()):
            return check(self.path, 48)

    def test_isolated_run(self):
        self.assertFalse(self.failed())

    def test_write_regression(self):
        self.batch['flat'] = [[1, 1.3]] * 48
        self.assertTrue(self.failed())

    def test_consistency_threshold(self):
        group = [r for r in self.rows if r['ef'] == 96 and r['mode'] == 'warm']
        for i, row in enumerate(group):
            row['candidate']['qps'] = row['baseline']['qps'] * (.8 if i < 35 else 1)
        self.assertFalse(self.failed())
        group[-1]['candidate']['qps'] *= .8
        self.assertTrue(self.failed())

    def test_tail_latency(self):
        for row in self.rows:
            row['candidate']['p99_us'] = 1.5 * row['baseline']['p99_us']
        self.assertTrue(self.failed())

    def test_missing_round(self):
        self.rows.pop()
        with self.assertRaises(ValueError):
            self.failed()

    def test_invalid_sample(self):
        self.batch['node'][1][0] = float('nan')
        with self.assertRaises(ValueError):
            self.failed()

    def test_incomplete_windows(self):
        for mode, key, bad in [('warm', 'inserts', 8), ('mixed', 'inserts', 0),
                               ('mixed', 'inserts', 8), ('mixed', 'inserts', 17),
                               ('mixed', 'queries', 0), ('warm', 'queries', 1),
                               ('mixed', 'queries', None), ('mixed', 'queries', 4096)]:
            for side in ('baseline', 'candidate'):
                sample = next(row[side] for row in self.rows if row['mode'] == mode)
                old = sample.pop(key)
                if bad is not None:
                    sample[key] = bad
                with self.subTest(mode=mode, key=key, value=bad, side=side), self.assertRaises(ValueError):
                    self.failed()
                sample[key] = old

    def test_writer_slowdown(self):
        for row in self.rows:
            if row['mode'] == 'mixed':
                row['candidate']['inserts'] = 16
        self.assertTrue(self.failed())

    def test_extended_profiles(self):
        src = Path(__file__).resolve().parents[1] / 'results/v0.1.6/linux-x64-mixed'
        with redirect_stdout(io.StringIO()):
            self.assertFalse(check(src, 96, "historical"))
        self.failed()
        sample = {"qps": 1024, "p95_us": 1, "p99_us": 2, "queries": 2048, "inserts": 24}
        def trials(count, **properties):
            return [dict(round=i, ef=ef, baseline=sample, candidate=sample.copy(), **properties)
                    for i in range(count) for ef in (34, 96)]
        java = trials(16, language="java")
        mixed = [self.audit, *trials(4, mode="mixed")]
        def check_ci(profile="refresh-ci"):
            for path, series in [("java.jsonl", java), ("sustained.jsonl", mixed)]:
                (self.path / path).write_text(chr(10).join(map(json.dumps, series)))
            with redirect_stdout(io.StringIO()):
                return check(self.path, 48, profile)
        self.assertFalse(check_ci("ci"))
        with self.assertRaisesRegex(ValueError, "catchup"):
            check_ci()
        self.batch["catchup"] = [[10, 10]] * 16
        self.failed()
        with self.assertRaisesRegex(ValueError, "Incomplete sustained"):
            check_ci()
        mixed = [self.audit, *trials(12, mode="mixed")]
        self.batch["catchup"] = [[10, 13]] * 16
        self.failed()
        self.assertTrue(check_ci())
        self.batch["catchup"] = [[10, 10]] * 16
        self.failed()
        self.assertFalse(check_ci())
        for row in mixed[1:]:
            row["candidate"]["inserts"] = 16
        self.assertTrue(check_ci())
        for row in mixed[1:]:
            row["candidate"]["inserts"] = 24
        for row in java:
            row["candidate"]["p95_us"] = 1.3
        self.assertTrue(check_ci())
        mixed[-1]['candidate']['inserts'] = 0
        with self.assertRaises(ValueError):
            check_ci()

    def test_release_requires_extended_controls(self):
        from shutil import copyfile
        src = Path(__file__).resolve().parents[1] / 'results/v0.1.7/linux-x64'
        (self.path / 'extended').mkdir()
        for file in ('batch.json', 'mixed.jsonl', 'sustained.jsonl', 'extended/java.jsonl'):
            copyfile(src / file, self.path / file)
        with redirect_stdout(io.StringIO()):
            for file in ('extended/batch.json', 'extended/node.jsonl'):
                with self.subTest(missing=file), self.assertRaises(FileNotFoundError) as error:
                    check(self.path, 96, 'release')
                self.assertEqual(Path(error.exception.filename), self.path / file)
                copyfile(src / file, self.path / file)
            self.assertFalse(check(self.path, 96, 'release'))
            path = self.path / 'sustained.jsonl'
            records = list(map(json.loads, path.read_text().splitlines()))
            for row in records[1:]:
                if row['ef'] == 96:
                    row['candidate']['inserts'] = 16
            path.write_text(''.join(json.dumps(row) + '\n' for row in records))
            self.assertTrue(check(self.path, 96, 'release'))

    def test_recorded_release_profile(self):
        directory = Path(__file__).resolve().parents[1] / "results/v0.1.11/linux-x64-sdk"
        with redirect_stdout(io.StringIO()) as output:
            self.assertFalse(check(directory, 96, "release"))
        self.assertEqual(output.getvalue(), (directory / "comparison.md").read_text())

    def test_small_reproducible_release_regression(self):
        with redirect_stdout(io.StringIO()):
            loss = [[1, .9781]] * 96
            self.assertFalse(regression("qps", loss, -.10))
            self.assertTrue(regression("qps", loss, -.10, precise=True))
            self.assertFalse(regression("qps", [[1, 1]] * 96, -.10, precise=True))
            self.assertTrue(regression("p95", [[1, 1.06]] * 48, .15, precise=True))

    def test_low_recall(self):
        self.audit['audit']['96']['recall'] = .98
        with self.assertRaises(ValueError):
            self.failed()


if __name__ == '__main__':
    unittest.main()
