"""模拟节点启动门禁，防止占用被忽略或周版本回退到旧运行库。"""
import contextlib
import io
import json
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class WeeklyNodeRunnerTest(unittest.TestCase):
    def run_case(self, safe):
        source = Path(__file__).with_name('dispatch_node_runner.py')
        namespace = runpy.run_path(str(source), init_globals={'WEEKLY93_MODE': True})
        main = namespace['main']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run_id = 'dispatch-ab-ep64-weekly93-20261205_020000'
            base = root / '.exp-validation' / run_id
            base.mkdir(parents=True)
            args = SimpleNamespace(node_rank=0, master='127.0.0.1', port=29793, run_id=run_id, base=base)
            process = Mock(pid=12345)
            process.wait.return_value = 0
            occupancy = SimpleNamespace(returncode=0 if safe else 1,
                                        stdout=json.dumps(dict(safe_to_use=safe)).encode())
            original_path = main.__globals__['Path']
            def mapped_path(value):
                return root if str(value) == '/home/c00996840/ai/exp' else original_path(value)
            with patch.dict(main.__globals__, Path=mapped_path), \
                 patch('argparse.ArgumentParser.parse_args', return_value=args), \
                 patch('signal.signal'), \
                 patch('subprocess.run', return_value=occupancy), \
                 patch('subprocess.Popen', return_value=process) as launch, \
                 contextlib.redirect_stdout(io.StringIO()):
                code = main()
            report = json.loads((root / 'run' / run_id / 'node-result.json').read_text())
            return code, report, launch

    def test_busy_device_never_starts_torchrun(self):
        code, report, launch = self.run_case(False)
        self.assertEqual(code, 1)
        self.assertFalse(report['launch_safe_to_use'])
        launch.assert_not_called()

    def test_weekly_launch_uses_only_weekly_runtime_and_artifacts(self):
        code, report, launch = self.run_case(True)
        self.assertEqual(code, 0)
        self.assertEqual(report['torchrun_exit_code'], 0)
        command = launch.call_args.args[0]
        self.assertIn('ASCEND_HOME_PATH=/home/c00996840/pkg/cann-9.3.0', command)
        self.assertIn('ASCEND_OPP_PATH=/home/c00996840/pkg/cann-9.3.0/opp', command)
        self.assertEqual(command[command.index('--expected-runtime-root') + 1], '/home/c00996840/pkg/cann-9.3.0')
        self.assertIn('dispatch-backend-weekly93/site', command[command.index('--backend-site') + 1].replace('\\', '/'))
        self.assertTrue(any('clock-focused-weekly93-cxx17/site' in value.replace('\\', '/') for value in command))
        self.assertFalse(any('/home/Ascend/cann-9.2.0' in value for value in command))


if __name__ == '__main__':
    unittest.main()
