"""Exercise the performance gate without timing the test machine."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from .benchmark_sdk import sdk_name
    from .check_performance import check
else:
    from benchmark_sdk import sdk_name
    from check_performance import check


class BenchmarkSdkTest(unittest.TestCase):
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


class PerformanceTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        src = Path(__file__).resolve().parents[1] / 'results/v0.1.4/nest1'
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

    def test_low_recall(self):
        self.audit['audit']['96']['recall'] = .98
        with self.assertRaises(ValueError):
            self.failed()


if __name__ == '__main__':
    unittest.main()
