"""监控续接只接受尚未启动的原部署，不覆盖已有运行或变化的控制器。"""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import ast

import shared_scan_remote as scan


class WaitingScanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        (self.home / 'controller').mkdir()
        (self.home / 'state').mkdir()
        body = b'pass\n'
        (self.home / 'controller/control.py').write_bytes(body)
        identity = dict(canary_deployment_id='9b08a18f05f9d8f2ff7320c29eb2c799c53b26af1af55073f292c5ef819d8d85',
                        selected_case_names=['case' + str(n) for n in range(108)],
                        controller_sha256={'control.py': hashlib.sha256(body).hexdigest()})
        deployment = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        manifest = dict(identity, deployment_id=deployment, split_summary_sha256='a' * 64)
        cfg = dict(deployment_id=deployment, selected_case_names=identity['selected_case_names'],
                   implementation='shared-urma-mem-ring8', batch_window_seconds=570, cooldown_seconds=60,
                   batch_size=108, root_prefix=str(scan.CANARY / 'suites') + '/')
        for name, value in (('MANIFEST.json', manifest), ('cluster.json', cfg),
                            ('admission.json', dict(status='WAITING_STABLE_IDLE', required_idle_seconds=60))):
            (self.home / name).write_text(json.dumps(value))
        self.patch = patch.object(scan, 'HOME', self.home)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_resume_preserves_original_config_and_controller(self):
        before = {p.relative_to(self.home): p.read_bytes() for p in self.home.rglob('*') if p.is_file()}
        cfg, manifest = scan.load_waiting_scan()
        self.assertEqual(cfg['deployment_id'], manifest['deployment_id'])
        self.assertEqual(before, {p.relative_to(self.home): p.read_bytes() for p in self.home.rglob('*') if p.is_file()})

    def test_rejects_any_launched_run(self):
        (self.home / 'latest.json').write_text('{}')
        with self.assertRaisesRegex(AssertionError, 'SCAN_ALREADY_LAUNCHED'):
            scan.load_waiting_scan()

    def test_rejects_orphan_execution_state(self):
        (self.home / 'state/dispatch-nightly-existing').mkdir()
        with self.assertRaisesRegex(AssertionError, 'EXECUTION_STATE_ALREADY_EXISTS'):
            scan.load_waiting_scan()

    def test_rejects_changed_controller(self):
        (self.home / 'controller/control.py').write_text('raise SystemExit(0)')
        with self.assertRaisesRegex(AssertionError, 'PREPARED_CONTROLLER_CHANGED'):
            scan.load_waiting_scan()


class ForeignAbortTests(unittest.TestCase):
    def evidence(self):
        devices = [dict(state='idle', foreign=0, processes=[]) for _ in range(8)]
        devices[0] = dict(state='busy', foreign=1, processes=[dict(exists=True, program='VLLM::Worker', task_tag=False, test_path=False)])
        nodes = [dict(node=n, status='PASS') for n in range(8)]
        nodes[3].update(status='FAIL', reason='FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY', occupancy_at_stop=dict(devices=devices))
        return dict(status='BLOCKED', reason='COMMON_ENVIRONMENT_FAILURE', npu_may_be_active=False,
                    cleanup=[dict(node=n, status='PASS', owned_remaining=0) for n in range(8)],
                    attempts=[dict(nodes=nodes, harvest=[dict(node=n, status='PASS', errors=[], failed_cases=[]) for n in range(8)])])

    def test_accepts_identified_foreign_abort_after_clean_release(self):
        scan.confirm_foreign_abort(self.evidence())

    def test_rejects_uncertain_ownership(self):
        data = self.evidence()
        data['attempts'][0]['nodes'][3]['occupancy_at_stop']['devices'][0]['processes'][0]['program'] = ''
        with self.assertRaisesRegex(AssertionError, 'FOREIGN_PROCESS_NOT_IDENTIFIED'):
            scan.confirm_foreign_abort(data)

    def test_rejects_additional_execution_errors(self):
        data = self.evidence()
        data['attempts'][0]['harvest'][0]['errors'] = [dict(message='payload failure')]
        with self.assertRaisesRegex(AssertionError, 'INTERRUPTION_HAS_ADDITIONAL_ERRORS'):
            scan.confirm_foreign_abort(data)

    def test_rejects_unconfirmed_cleanup(self):
        data = self.evidence()
        data['cleanup'][0]['owned_remaining'] = 1
        with self.assertRaisesRegex(AssertionError, 'PREVIOUS_CLEANUP_UNCONFIRMED'):
            scan.confirm_foreign_abort(data)

    def init_evidence(self):
        data = self.evidence()
        data.update(run_id='pod94-shared-scan-20261210T021129Z-42c110', cases_passed=0, cases_failed=0)
        data['attempts'][0]['harvest'][4].update(common_environment_error=True,
            errors=[dict(message='FAIL 创建 communicator code=-4')])
        return data

    def test_inspected_init_disconnect_requires_explicit_exception(self):
        data = self.init_evidence()
        with self.assertRaisesRegex(AssertionError, 'INTERRUPTION_HAS_ADDITIONAL_ERRORS'):
            scan.confirm_foreign_abort(data)
        scan.confirm_foreign_abort(data, inspected_init_disconnect=True)

    def test_inspection_does_not_allow_payload_or_other_init_errors(self):
        data = self.init_evidence()
        data['attempts'][0]['harvest'][4]['errors'][0]['message'] = 'FAIL payload validation'
        with self.assertRaisesRegex(AssertionError, 'UNINSPECTED_INIT_ERROR'):
            scan.confirm_foreign_abort(data, inspected_init_disconnect=True)


class IdleWindowTests(unittest.TestCase):
    def test_requires_full_three_minutes_before_controller_start(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / 'state').mkdir()
            (home / 'logs').mkdir()
            clock = [0.0]
            cfg = dict(revision='589a3af5ca92d774a29097f712854b68c88f1afd', host='seed', deployment_id='a' * 64)

            def gate(node, source, timeout, label):
                fields = ast.literal_eval(source.split('\n', 1)[0].split('=', 1)[1])
                return dict(node=node, status='OBSERVED', run_id=fields['run_id'], revision=cfg['revision'],
                            transport_exit=0, devices=[dict(state='idle') for _ in range(8)])

            def launch(settings):
                self.assertGreaterEqual(clock[0], 180)
                raise RuntimeError('LAUNCH_OBSERVED')

            with patch.object(scan, 'HOME', home), patch.object(scan, 'CONFIG', dict(stable_idle_seconds=180), create=True), \
                 patch('time.monotonic', side_effect=lambda: clock[0]), \
                 patch('time.sleep', side_effect=lambda seconds: clock.__setitem__(0, clock[0]+seconds)):
                with self.assertRaisesRegex(RuntimeError, 'LAUNCH_OBSERVED'):
                    scan.watch_and_run(cfg, {}, {}, launch, SimpleNamespace(call=gate), 'pass')


if __name__ == '__main__':
    unittest.main()
