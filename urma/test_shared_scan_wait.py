"""监控续接只接受尚未启动的原部署，不覆盖已有运行或变化的控制器。"""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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


if __name__ == '__main__':
    unittest.main()
