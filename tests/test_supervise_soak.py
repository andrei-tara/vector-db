"""Exercise retry decisions without running a day-long benchmark."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from argparse import Namespace

from tools import supervise_soak as supervisor


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.args = Namespace(out=self.root, seconds=10, checkpoint=5, retries=1)

    def run_attempt(self, args, folder, lock):
        for side in supervisor.SIDES:
            events = [dict(event='started', seconds=10)]
            for rows in [50000, 50040, 50080]:
                for ef, recall in [(34, .95), (96, .99)]:
                    events.append(dict(event='recall', ef=ef, rows=rows, recall=recall))
                if rows > 50000:
                    events.append(dict(event='complete' if rows == 50080 else 'checkpoint',
                                       rows=rows, elapsed=(rows-50000)/8,
                                       searches=32*(rows-50000)))
            (folder/(side+'.log')).write_text(''.join(json.dumps(e)+'\n' for e in events))
        return True

    def test_restart_from_zero_and_stop_after_success(self):
        def interrupted(args, folder, lock):
            return False if folder.name == '1' else self.run_attempt(args, folder, lock)
        with patch.object(supervisor, 'run_pair', side_effect=interrupted) as run:
            self.assertEqual(supervisor.supervise(self.args, None), 0)
            self.assertEqual(supervisor.supervise(self.args, None), 0)
            self.assertEqual(run.call_count, 2)
        self.assertEqual(json.loads((self.root/'state.json').read_text()),
                         dict(status='passed', attempt=2))

    def test_error_does_not_retry(self):
        with patch.object(supervisor, 'run_pair', side_effect=RuntimeError('worker error')) as run:
            with self.assertRaises(RuntimeError):
                supervisor.supervise(self.args, None)
            self.assertEqual(supervisor.supervise(self.args, None), 1)
            self.assertEqual(run.call_count, 1)

    def test_incomplete_or_bad_recall_never_passes(self):
        log = self.root/'run.log'
        for text in ['', '{"event":"recall","ef":96,"recall":0.98}', 'Traceback (most recent call last):']:
            log.write_text(text)
            with self.assertRaises(ValueError):
                supervisor.audit(log, 10, 5, True)

    def test_bounded_retries(self):
        with patch.object(supervisor, 'run_pair', return_value=False) as run:
            with self.assertRaisesRegex(RuntimeError, 'retry limit'):
                supervisor.supervise(self.args, None)
            self.assertEqual(run.call_count, 2)
