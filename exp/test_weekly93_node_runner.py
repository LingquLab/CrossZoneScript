"""模拟节点启动门禁，防止占用被忽略或周版本回退到旧运行库。"""
import contextlib
import io
import json
from pathlib import Path
import runpy
import signal
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


class WeeklyNodeRunnerTest(unittest.TestCase):
    def run_case(self, safe, coordinated=False, peer_failed=False, collective=False, nnodes=8, business=False, npu_range=None, business32=False):
        source = Path(__file__).with_name('dispatch_node_runner.py')
        namespace = runpy.run_path(str(source), init_globals={'WEEKLY93_MODE': True})
        main = namespace['main']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run_id = 'dispatch-ab-ep64-weekly93-20261205_020000'
            base = root / '.exp-validation' / run_id
            base.mkdir(parents=True)
            args = SimpleNamespace(node_rank=0, master='127.0.0.1', port=29793, run_id=run_id, base=base,
                                   coordinated_start=coordinated, rendezvous_timeout=60, collective_only=collective,
                                   execution_timeout=240 if collective else 900, nnodes=nnodes, business_ep16=business,
                                   hccl_npu_socket_port_range=npu_range, business_ep32=business32)
            process = Mock(pid=12345)
            process.wait.return_value = 0
            process.poll.return_value = None
            launch = Mock(return_value=process)
            def release(*args, **kwargs):
                self.assertFalse(launch.called, 'torchrun started before cluster release')
            gate = Mock(side_effect=release)
            wait = Mock(side_effect=AssertionError('peer_failed_abort_owned_process') if peer_failed else None, return_value=0)
            occupancy = SimpleNamespace(returncode=0 if safe else 1,
                                        stdout=json.dumps(dict(safe_to_use=safe)).encode())
            original_path = main.__globals__['Path']
            def mapped_path(value):
                return root if str(value) == '/home/c00996840/ai/exp' else original_path(value)
            with patch.dict(main.__globals__, Path=mapped_path, wait_for_release=gate, wait_owned_process=wait), \
                 patch('argparse.ArgumentParser.parse_args', return_value=args), \
                 patch('signal.signal'), \
                 patch('subprocess.run', return_value=occupancy), \
                 patch('subprocess.Popen', launch), \
                 patch('os.killpg', create=True) as kill, \
                 contextlib.redirect_stdout(io.StringIO()):
                code = main()
            report = json.loads((root / 'run' / run_id / 'node-result.json').read_text())
            return code, report, launch, kill, gate

    def test_busy_device_never_starts_torchrun(self):
        code, report, launch, _, _ = self.run_case(False)
        self.assertEqual(code, 1)
        self.assertFalse(report['launch_safe_to_use'])
        launch.assert_not_called()

    def test_weekly_launch_uses_only_weekly_runtime_and_artifacts(self):
        code, report, launch, _, _ = self.run_case(True)
        self.assertEqual(code, 0)
        self.assertEqual(report['torchrun_exit_code'], 0)
        command = launch.call_args.args[0]
        self.assertIn('ASCEND_HOME_PATH=/home/c00996840/pkg/cann-9.3.0', command)
        self.assertIn('ASCEND_OPP_PATH=/home/c00996840/pkg/cann-9.3.0/opp', command)
        self.assertEqual(command[command.index('--expected-runtime-root') + 1], '/home/c00996840/pkg/cann-9.3.0')
        self.assertIn('dispatch-backend-weekly93/site', command[command.index('--backend-site') + 1].replace('\\', '/'))
        self.assertTrue(any('clock-focused-weekly93-cxx17/site' in value.replace('\\', '/') for value in command))
        self.assertFalse(any('/home/Ascend/cann-9.2.0' in value for value in command))
        self.assertIn('--rdzv-conf=timeout=60', command)

    def test_cluster_release_precedes_torchrun(self):
        code, _, launch, _, gate = self.run_case(True, coordinated=True)
        self.assertEqual(code, 0)
        gate.assert_called_once()
        launch.assert_called_once()

    def test_collective_probe_does_not_launch_business_worker(self):
        code, _, launch, _, _ = self.run_case(True, coordinated=True, collective=True)
        self.assertEqual(code, 0)
        command = launch.call_args.args[0]
        self.assertTrue(any(value.endswith('collective_worker.py') for value in command))
        self.assertFalse(any(value.endswith('dispatch_ab_bench.py') for value in command))
        self.assertIn('PYTHONPATH=', command)
        self.assertNotIn('--backend-site', command)
        self.assertEqual(command[command.index('--payload-bytes')+1], '2304')

    def test_peer_failure_terminates_only_owned_process_group(self):
        code, report, _, kill, _ = self.run_case(True, coordinated=True, peer_failed=True)
        self.assertEqual(code, 1)
        self.assertEqual(report['reason'], 'peer_failed_abort_owned_process')
        kill.assert_called_once_with(12345, signal.SIGTERM)
        self.assertFalse(report['forced_kill'])

    def test_two_host_collective_uses_sixteen_ranks(self):
        code, _, launch, _, _ = self.run_case(True, coordinated=True, collective=True, nnodes=2)
        self.assertEqual(code, 0)
        command = launch.call_args.args[0]
        self.assertIn('--nnodes=2', command)
        self.assertEqual(command[command.index('--expected-world') + 1], '16')

    def test_two_host_business_runs_clock_and_deepep_smoke(self):
        code, _, launch, _, _ = self.run_case(True, coordinated=True, nnodes=2, business=True)
        self.assertEqual(code, 0)
        command = launch.call_args.args[0]
        self.assertIn('--nnodes=2', command)
        self.assertIn('--allow-ep16', command)
        self.assertIn('--profile-kernels', command)
        self.assertIn('--backend-site', command)
        self.assertTrue(any(value.endswith('dispatch_ab_bench.py') for value in command))
        self.assertEqual(command[command.index('--warmup') + 1], '1')
        self.assertEqual(command[command.index('--iterations') + 1], '2')

    def test_busy_two_host_business_never_starts_torchrun(self):
        code, _, launch, _, _ = self.run_case(False, coordinated=True, nnodes=2, business=True)
        self.assertEqual(code, 1)
        launch.assert_not_called()

    def test_explicit_npu_port_range_only_changes_child_environment(self):
        code, report, launch, _, _ = self.run_case(True, coordinated=True, nnodes=2, business=True, npu_range='31000-31127')
        self.assertEqual(code, 0)
        command = launch.call_args.args[0]
        value = 'HCCL_NPU_SOCKET_PORT_RANGE=31000-31127'
        self.assertIn(value, command)
        self.assertLess(command.index(value), command.index('/home/anaconda3/envs/arc-vexa/bin/python'))
        self.assertEqual(report['hccl_npu_socket_port_range'], '31000-31127')
        _, _, launch, _, _ = self.run_case(True)
        self.assertFalse(any(v.startswith('HCCL_NPU_SOCKET_PORT_RANGE=') for v in launch.call_args.args[0]))

    def test_invalid_npu_port_range_is_rejected_before_launch(self):
        for value in ('0-10', '65530-65536', '32000-31000', '31000;bad'):
            with self.subTest(value=value), self.assertRaises(AssertionError):
                self.run_case(True, coordinated=True, nnodes=2, business=True, npu_range=value)

    def test_four_host_business_runs_thirty_two_ranks_with_explicit_ports(self):
        code, _, launch, _, _ = self.run_case(True, coordinated=True, nnodes=4, business32=True, npu_range='31000-31127')
        self.assertEqual(code, 0)
        command = launch.call_args.args[0]
        self.assertIn('--nnodes=4', command)
        self.assertIn('--allow-ep32', command)
        self.assertNotIn('--allow-ep16', command)
        self.assertEqual(command[command.index('--iterations') + 1], '2')

    def test_busy_four_host_business_never_starts_worker(self):
        code, _, launch, _, _ = self.run_case(False, coordinated=True, nnodes=4, business32=True)
        self.assertEqual(code, 1)
        launch.assert_not_called()

    def test_eight_host_formal_run_preserves_original_sampling(self):
        code, _, launch, _, _ = self.run_case(True, coordinated=True, nnodes=8, npu_range='31000-31127')
        self.assertEqual(code, 0)
        command = launch.call_args.args[0]
        self.assertIn('--nnodes=8', command)
        self.assertEqual(command[command.index('--warmup') + 1], '3')
        self.assertEqual(command[command.index('--iterations') + 1], '20')
        self.assertIn('--profile-kernels', command)
        self.assertIn('HCCL_NPU_SOCKET_PORT_RANGE=31000-31127', command)

    def test_abort_and_timeout_cannot_release_a_waiting_node(self):
        namespace = runpy.run_path(str(Path(__file__).with_name('dispatch_node_runner.py')))
        wait = namespace['wait_for_release']
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            abort = output / 'launch-abort.json'
            abort.write_text('{}')
            with self.assertRaisesRegex(AssertionError, 'aborted'):
                wait(output, 'run-id')
            abort.unlink()
            with patch('time.monotonic', side_effect=[0, 181]):
                with self.assertRaisesRegex(TimeoutError, 'release_timeout'):
                    wait(output, 'run-id')
            (output / 'launch-release.json').write_text(json.dumps(dict(run_id='another-run')))
            with self.assertRaisesRegex(AssertionError, 'run_mismatch'):
                wait(output, 'run-id')


if __name__ == '__main__':
    unittest.main()
