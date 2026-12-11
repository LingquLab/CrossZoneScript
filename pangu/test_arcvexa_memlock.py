"""在蓝区模拟进程限额，验证生成的 Linux 验证入口；不修改本机限额。"""
import contextlib
import io
import json
import subprocess
import types
import unittest
from unittest.mock import patch

import arcvexa_mc2_16p as smoke


TARGET = 268435456


class MemlockTests(unittest.TestCase):
    def run_permission_probe(self, original, *, sudo_exit=0, soft_denied=False):
        state = list(original)
        fake_resource = types.ModuleType('resource')
        fake_resource.RLIMIT_MEMLOCK = 8
        fake_resource.RLIM_INFINITY = -1
        fake_resource.getrlimit = lambda _: tuple(state)
        changes = []

        def set_limit(_, limits):
            if soft_denied and tuple(limits) != original:
                raise PermissionError('simulated denial')
            changes.append(tuple(limits))
            state[:] = limits

        fake_resource.setrlimit = set_limit

        def sudo_run(argv, **kwargs):
            self.assertEqual(argv[:3], ['sudo', '-n', '/usr/bin/prlimit'])
            self.assertEqual(argv[-1], '--memlock=268435456:268435456')
            self.assertEqual(kwargs['timeout'], 6)
            if sudo_exit == 0:
                state[:] = (TARGET, TARGET)
            return types.SimpleNamespace(returncode=sudo_exit, stderr='denied' if sudo_exit else '')

        with patch.object(smoke, 'remote', side_effect=lambda _, source, **kw: source):
            source = smoke.check_scoped_memlock('unused-host', TARGET)
        fake_os = types.ModuleType('os')
        fake_os.getuid = lambda: 1000
        fake_os.getpid = lambda: 1234
        with patch.dict('sys.modules', {'resource': fake_resource, 'os': fake_os}), \
                patch.object(subprocess, 'run', side_effect=sudo_run) as sudo, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            exec(compile(source, '<permission-probe>', 'exec'), {})
        result = json.loads(output.getvalue().removeprefix(smoke.REMOTE_MARKER))
        self.assertEqual(state, list(original))
        self.assertEqual(result['restored'], list(original))
        return result, changes, sudo.call_count

    def test_sufficient_hard_limit_preserved(self):
        for hard in (TARGET, TARGET * 2, -1):
            with self.subTest(hard=hard):
                result, changes, calls = self.run_permission_probe((67108864, hard))
                self.assertTrue(result['ready'])
                self.assertEqual(result['changed'], [TARGET, hard])
                self.assertEqual(changes, [(TARGET, hard), (67108864, hard)])
                self.assertEqual(calls, 0)

    def test_existing_high_soft_limit_restored(self):
        result, _, calls = self.run_permission_probe((TARGET * 2, -1))
        self.assertTrue(result['ready'])
        self.assertEqual(calls, 0)

    def test_insufficient_hard_limit_scoped_sudo(self):
        result, _, calls = self.run_permission_probe((67108864, 67108864))
        self.assertTrue(result['ready'])
        self.assertEqual(result['method'], 'sudo_prlimit')
        self.assertEqual(calls, 1)

    def test_sudo_denied_stops_probe(self):
        result, changes, calls = self.run_permission_probe((67108864, 67108864), sudo_exit=1)
        self.assertFalse(result['ready'])
        self.assertEqual(changes, [])
        self.assertEqual(calls, 1)

    def test_soft_limit_denied_does_not_fall_back_to_sudo(self):
        result, changes, calls = self.run_permission_probe((67108864, -1), soft_denied=True)
        self.assertFalse(result['ready'])
        self.assertEqual(changes, [])
        self.assertEqual(calls, 0)

    def test_default_worker_unchanged_and_generated_worker_compiles(self):
        self.assertEqual(smoke.locked_worker_source(), smoke.LOCKED_WORKER)
        source = smoke.locked_worker_source(TARGET)
        compile(source, '<locked-worker>', 'exec')
        self.assertLess(source.index('if not change[\'ready\']:'), source.index('os.execv('))
        self.assertNotIn('__REQUESTED_BYTES__', source)

    def test_collective_limit_acceptance(self):
        for limits in ([TARGET, TARGET], [TARGET, TARGET * 2], [TARGET, -1]):
            self.assertTrue(smoke.memlock_matches(limits, TARGET))
        for limits in (None, [], [TARGET], [67108864, TARGET], [TARGET, 67108864]):
            self.assertFalse(smoke.memlock_matches(limits, TARGET))


if __name__ == '__main__':
    unittest.main()
