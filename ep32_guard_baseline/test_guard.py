"""CPU-only regressions for interruption and identity-safe owned cleanup."""
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid

from guard import Guard, OwnedSession, process_pids


class GuardTests(unittest.TestCase):
    def test_process_tables(self):
        self.assertEqual(process_pids('Process ID : 123\n'), [123])
        self.assertEqual(process_pids('| NPU ID | Process id | Process name |\n'
                                      '| 1 | 234 | python |'), [234])
        self.assertEqual(process_pids('No process in device.'), [])

    def test_actual_inline_process_memory_record(self):
        self.assertEqual(process_pids('\tNPU ID : 0\n\tProcess id:128372  '
                                      'Process name:alltoall_test     Process memory(MB):25276\n'),
                         [128372])

    def test_owned_cleanup_does_not_signal_unrelated_process(self):
        nonce = uuid.uuid4().hex
        own = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(60)'],
                               env=dict(os.environ, DEEPEP_CANN93_EXPERIMENT=nonce),
                               start_new_session=True)
        unrelated = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(60)'],
                                     start_new_session=True)
        try:
            owner = OwnedSession(own, nonce, lambda *a, **k: None)
            self.assertTrue(owner.is_owned_pid(own.pid))
            self.assertFalse(owner.is_owned_pid(unrelated.pid))
            self.assertTrue(owner.stop(.1))
            own.wait(timeout=3)
            self.assertIsNone(unrelated.poll())
        finally:
            for p in (own, unrelated):
                if p.poll() is None:
                    p.terminate()
                p.wait(timeout=3)

    def exercise(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            rd, wr = os.pipe()
            source = os.fdopen(rd)
            writer = os.fdopen(wr, 'w', buffering=1)
            output = io.StringIO()
            calls = []

            def probe(owner, budget):
                calls.append(owner)
                if len(calls) >= 3 and mode == 'foreign':
                    return dict(available=False, reason='foreign_occupation')
                if len(calls) >= 3 and mode == 'probe_failure':
                    raise RuntimeError('probe failed')
                return dict(available=True)

            config = dict(evidence_root=str(Path(tmp) / 'run'), nonce=uuid.uuid4().hex,
                          argv=[sys.executable, '-c', 'import time;time.sleep(60)'],
                          cwd=tmp, run_interval=.02, heartbeat_timeout=2, term_grace=.1)
            guard = Guard(config, source, output, probe)
            results = []
            thread = threading.Thread(target=lambda: results.append(guard.run()))
            thread.start()
            try:
                writer.write(json.dumps(dict(action='heartbeat')) + '\n')
                writer.write(json.dumps(dict(action='arm')) + '\n')
                writer.write(json.dumps(dict(action='launch')) + '\n')
                deadline = time.monotonic() + 3
                while guard.child is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(guard.child)
                if mode == 'eof':
                    writer.close()
                elif mode == 'coordinator':
                    writer.write(json.dumps(dict(action='stop', reason='peer foreign PID')) + '\n')
                thread.join(timeout=6)
                self.assertFalse(thread.is_alive())
                self.assertFalse(results[0]['samples_acceptable'])
                self.assertEqual(results[0]['status'], 'INTERRUPTED_REJECT_SAMPLES')
                self.assertTrue(results[0]['cleanup_confirmed'])
                guard.child.wait(timeout=3)
            finally:
                if not writer.closed:
                    writer.close()
                if guard.child and guard.child.poll() is None:
                    guard.owner.stop(.1)
                    guard.child.wait(timeout=3)
                source.close()

    def test_foreign_device_process(self):
        self.exercise('foreign')

    def test_probe_failure(self):
        self.exercise('probe_failure')

    def test_control_eof(self):
        self.exercise('eof')

    def test_peer_cancellation(self):
        self.exercise('coordinator')


if __name__ == '__main__':
    unittest.main()
