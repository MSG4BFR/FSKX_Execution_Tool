"""Runs of the same model are taken one after the other; different models do not wait for each other."""
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import engine


class RunLockTests(unittest.TestCase):
    def run_many(self, names):
        active, peak, order = [], [0], []
        guard = threading.Lock()

        def fake(fskx, scenario, values, progress=None, injections=None):
            with guard:
                active.append(fskx)
                peak[0] = max(peak[0], active.count(fskx))
                order.append(('start', values))
            time.sleep(0.05)
            with guard:
                active.remove(fskx)
                order.append(('end', values))
            return {'ok': True}

        with patch.object(engine, '_execute', fake):
            threads = [threading.Thread(target=engine.execute, args=(n, None, {'i': i}))
                       for i, n in enumerate(names)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        return peak[0], order

    def test_the_same_model_never_runs_twice_at_once(self):
        peak, order = self.run_many(['a__11111111.fskx'] * 4)
        self.assertEqual(peak, 1)
        self.assertEqual([kind for kind, _ in order], ['start', 'end'] * 4)  # start-end pairs: no overlap

    def test_different_models_run_at_the_same_time(self):
        started = threading.Barrier(2, timeout=2)

        def fake(fskx, *a, **k):
            started.wait()  # both must be inside at once, or this times out
            return {'ok': True}

        with patch.object(engine, '_execute', fake):
            threads = [threading.Thread(target=engine.execute, args=(n, None, {}))
                       for n in ('a__11111111.fskx', 'b__22222222.fskx')]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual(started.n_waiting, 0)

    def test_a_waiting_run_says_so_and_a_failure_releases_the_lock(self):
        notes = []
        gate, entered = threading.Event(), threading.Event()

        def slow(fskx, *a, **k):
            entered.set()
            gate.wait(2)
            raise RuntimeError('boom')

        with patch.object(engine, '_execute', slow):
            first = threading.Thread(target=lambda: self._swallow(engine.execute, 'a__11111111.fskx'))
            first.start()
            entered.wait(2)
            second = threading.Thread(target=lambda: self._swallow(engine.execute, 'a__11111111.fskx', notes.append))
            second.start()
            time.sleep(0.1)
            self.assertEqual(notes, ['Waiting for another run of this model to finish…'])
            gate.set()
            first.join()
            second.join()
        with patch.object(engine, '_execute', lambda *a, **k: {'ok': True}):
            self.assertEqual(engine.execute('a__11111111.fskx', None, {}), {'ok': True})  # not stuck

    @staticmethod
    def _swallow(fn, name, progress=None):
        try:
            fn(name, None, {}, progress)
        except RuntimeError:
            pass


if __name__ == '__main__':
    unittest.main()


class RunIdTests(unittest.TestCase):
    def test_runs_in_the_same_second_get_different_ids(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, patch.object(engine, 'WORK_DIR', tmp), \
                patch.object(engine.time, 'strftime', return_value='20261217_130137'):
            ids = []
            for _ in range(3):
                run_id = engine._new_run_id('model__84a1aaa7')
                os.makedirs(os.path.join(tmp, '_results', 'model__84a1aaa7', run_id))
                ids.append(run_id)
        self.assertEqual(ids, ['20261217_130137', '20261217_130137_2', '20261217_130137_3'])
        self.assertEqual(sorted(ids), ids)  # the run history lists newest first by sorting the names
