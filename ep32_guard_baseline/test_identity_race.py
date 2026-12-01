"""Offline ownership/query races. All npu-smi calls and synthetic PID reads are mocked."""
import ast
import importlib.util
import pathlib
import threading
import types
import unittest
from unittest.mock import patch
import guard

HERE = pathlib.Path(__file__).parent
spec = importlib.util.spec_from_file_location('guard_before', HERE / 'guard_before.py')
old = importlib.util.module_from_spec(spec)
spec.loader.exec_module(old)
PID = 3968860
TICK = 32278132
CARD = 12


class Model:
    def __init__(self):
        self.alive = True
        self.state = 'R'
        self.tick = TICK
        self.nonce = True
        self.exit_in_health = False
        self.empty_on_second_memory = False
        self.fail_memory = False
        self.fail_kind = None
        self.unparsed_memory = False
        self.conflicting_memory = False
        self.fail_nonce = False
        self.change_in_capture = None
        self.accept_capture = True
        self.memory_calls = 0
        self.captures = 0

    def stat(self, pid):
        if not self.alive:
            raise FileNotFoundError(pid)
        return dict(pid=pid, state=self.state, start_ticks=self.tick,
                    ppid=3966223, pgid=3966223, sid=3966223)

    def tagged(self, pid, nonce):
        if self.fail_nonce:
            raise PermissionError('synthetic environment read failure')
        if not self.alive:
            raise FileNotFoundError(pid)
        return self.nonce

    def run(self, argv, **kwargs):
        assert argv[:2] == ['npu-smi', 'info']
        if '-l' in argv:
            text = ''.join(f'NPU ID : {i}\n' for i in range(16))
        else:
            kind = argv[argv.index('-t') + 1]
            card = int(argv[argv.index('-i') + 1])
            if card == CARD and self.fail_kind == kind:
                return types.SimpleNamespace(returncode=1, stdout='', stderr='synthetic query failure')
            if kind == 'proc-mem':
                if card == CARD:
                    self.memory_calls += 1
                    text = ('No process in device.' if self.empty_on_second_memory
                            and self.memory_calls >= 2 else f'Process ID : {PID}\n')
                    if self.unparsed_memory:
                        text = 'unrecognized occupancy payload'
                    if self.conflicting_memory:
                        text += 'No process in device.'
                    if self.fail_memory:
                        return types.SimpleNamespace(returncode=1, stdout=text, stderr='query failed')
                else:
                    text = 'No process in device.'
            elif kind == 'health':
                if card == CARD and self.exit_in_health:
                    self.alive = False
                text = 'Health Status : OK\n'
            else:
                text = 'Fault Event Count : 0\n'
        return types.SimpleNamespace(returncode=0, stdout=text, stderr='')


class Owner:
    def __init__(self, model):
        self.model = model
        self.nonce = 'private-test-nonce'
        self.root = dict(pid=3966223, start_ticks=TICK - 10)
        self.handles = {PID: (dict(pid=PID, start_ticks=TICK), None)}
        self.lock = threading.Lock()

    def capture(self, row):
        self.model.captures += 1
        if self.model.change_in_capture == 'exit':
            self.model.alive = False
        if self.model.change_in_capture == 'reuse':
            self.model.tick += 1
        return self.model.accept_capture

    def is_owned_pid(self, pid):
        return self.model.alive and self.model.state != 'Z' and self.model.nonce


class IdentityRaceTests(unittest.TestCase):
    def take(self, model, owner=True, module=guard):
        with patch.object(module.subprocess, 'run', model.run), patch.object(module, 'proc_stat', model.stat):
            if module is guard:
                with patch.object(module, '_nonce_matches', model.tagged):
                    return module.snapshot(Owner(model) if owner else None)
            return module.snapshot(Owner(model) if owner else None)

    def card(self, result):
        return next(x for x in result['cards'] if x['card'] == CARD)

    def test_reproduce_old_health_query_exit_race(self):
        model = Model()
        model.exit_in_health = True
        result = self.take(model, module=old)
        self.assertEqual(result['reason'], 'foreign_device_process')
        self.assertEqual(self.card(result)['foreign_pids'], [PID])

    def test_live_identity_captured_before_health(self):
        model = Model()
        model.exit_in_health = True
        result = self.take(model)
        self.assertTrue(result['available'])
        card = self.card(result)
        self.assertEqual(card['own_pids'], [PID])
        obs = card['identity_observations'][0]
        self.assertTrue(obs['nonce_matches'])
        self.assertEqual(obs['identity']['start_ticks'], TICK)
        self.assertLessEqual(card['queries']['memory']['finished_monotonic'], obs['started_monotonic'])
        self.assertLessEqual(obs['finished_monotonic'], card['queries']['health']['started_monotonic'])

    def test_dead_cached_pid_never_whitelisted(self):
        model = Model()
        model.alive = False
        result = self.take(model)
        self.assertFalse(result['available'])
        card = self.card(result)
        self.assertEqual(card['own_pids'], [])
        self.assertEqual(card['identity_unverifiable_pids'], [PID])
        self.assertEqual(model.memory_calls, 1)
        self.assertEqual(card['identity_observations'][0]['cached_start_ticks'], TICK)

    def test_dead_cached_pid_does_not_retry_to_hide_uncertainty(self):
        model = Model()
        model.alive = False
        model.empty_on_second_memory = True
        result = self.take(model)
        self.assertFalse(result['available'])
        card = self.card(result)
        self.assertEqual(model.memory_calls, 1)
        self.assertEqual(len(card['memory_samples']), 1)
        self.assertEqual(card['identity_observations'][0]['reason'], 'PROCESS_GONE')
        self.assertEqual(card['own_pids'], [])

    def test_real_foreign_process_blocks_without_retry(self):
        model = Model()
        model.nonce = False
        result = self.take(model)
        self.assertFalse(result['available'])
        self.assertEqual(result['reason'], 'foreign_device_process')
        self.assertEqual(self.card(result)['foreign_pids'], [PID])
        self.assertEqual(model.memory_calls, 1)

    def test_reused_pid_blocks_even_with_same_nonce(self):
        for nonce in (False, True):
            with self.subTest(nonce=nonce):
                model = Model()
                model.tick += 1
                model.nonce = nonce
                result = self.take(model)
                self.assertFalse(result['available'])
                self.assertEqual(self.card(result)['identity_observations'][0]['reason'], 'PID_REUSED')
                self.assertEqual(model.memory_calls, 1)
                self.assertEqual(model.captures, 0)

    def test_pid_reuse_during_capture_blocks(self):
        model = Model()
        model.change_in_capture = 'reuse'
        result = self.take(model)
        self.assertFalse(result['available'])
        self.assertEqual(self.card(result)['identity_observations'][0]['reason'], 'PID_REUSED_DURING_OBSERVATION')

    def test_exit_during_capture_remains_unverifiable(self):
        model = Model()
        model.change_in_capture = 'exit'
        model.empty_on_second_memory = True
        result = self.take(model)
        self.assertFalse(result['available'])
        self.assertEqual(model.memory_calls, 1)
        self.assertEqual(self.card(result)['identity_observations'][0]['reason'], 'PROCESS_GONE')

    def test_query_failure_stays_blocked(self):
        model = Model()
        model.fail_memory = True
        result = self.take(model)
        self.assertFalse(result['available'])
        self.assertFalse(self.card(result)['verified'])
        self.assertEqual(model.memory_calls, 1)

    def test_conflicting_query_stays_blocked(self):
        model = Model()
        model.conflicting_memory = True
        result = self.take(model)
        self.assertFalse(result['available'])
        self.assertEqual(model.memory_calls, 1)

    def test_environment_read_failure_stays_blocked(self):
        model = Model()
        model.fail_nonce = True
        result = self.take(model)
        self.assertFalse(result['available'])
        obs = self.card(result)['identity_observations'][0]
        self.assertEqual(obs['error_type'], 'PermissionError')
        self.assertIsNone(obs['nonce_matches'])
        self.assertEqual(model.memory_calls, 1)

    def test_capture_rejection_stays_blocked(self):
        model = Model()
        model.accept_capture = False
        result = self.take(model)
        self.assertFalse(result['available'])
        self.assertEqual(self.card(result)['identity_observations'][0]['reason'], 'CAPTURE_REJECTED')
        self.assertEqual(model.memory_calls, 1)

    def test_no_owner_never_accepts_a_busy_card(self):
        result = self.take(Model(), owner=False)
        self.assertFalse(result['available'])
        self.assertEqual(self.card(result)['identity_observations'][0]['reason'], 'NO_ACTIVE_OWNER')

    def test_health_query_failure_remains_blocked(self):
        model = Model()
        model.fail_kind = 'health'
        self.assertFalse(self.take(model)['available'])

    def test_fault_query_failure_remains_blocked(self):
        model = Model()
        model.fail_kind = 'current-fault-event'
        self.assertFalse(self.take(model)['available'])

    def test_unparsed_memory_query_remains_blocked(self):
        model = Model()
        model.unparsed_memory = True
        result = self.take(model)
        self.assertFalse(result['available'])
        self.assertEqual(model.captures, 0)
        self.assertEqual(model.memory_calls, 1)

    def test_zombie_cached_pid_remains_blocked(self):
        model = Model()
        model.state = 'Z'
        result = self.take(model)
        self.assertFalse(result['available'])
        self.assertEqual(self.card(result)['identity_observations'][0]['reason'], 'PROCESS_ZOMBIE')
        self.assertEqual(model.captures, 0)

    def test_failed_or_conflicting_query_never_reports_idle(self):
        model = Model()
        model.fail_memory = True
        model.conflicting_memory = True
        result = self.take(model)
        self.assertFalse(result['available'])
        self.assertFalse(self.card(result)['idle'])
        self.assertFalse(self.card(result)['verified'])

    def test_ownership_and_cleanup_code_unchanged(self):
        before = ast.parse((HERE / 'guard_before.py').read_text())
        after = ast.parse((HERE / 'guard.py').read_text())
        for name in ('OwnedSession', 'Guard'):
            a = next(x for x in before.body if isinstance(x, ast.ClassDef) and x.name == name)
            b = next(x for x in after.body if isinstance(x, ast.ClassDef) and x.name == name)
            self.assertEqual(ast.dump(a, include_attributes=False), ast.dump(b, include_attributes=False))


if __name__ == '__main__':
    unittest.main()
