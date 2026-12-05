"""验证两机业务拓扑、均衡路由及原任务进程退出门禁；不调用 NPU。"""
from collections import Counter
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import Mock, patch
from dispatch_ab_bench import balanced_routes
from dispatch_node_ops import verify_failed_run_exit, verify_preworker_exit
from dispatch_ep64_remote import wait_stable_idle, validate_idle_wait_retry


class Ep16BusinessTest(unittest.TestCase):
    def test_idle_timeout_retry_requires_no_worker_effects(self):
        hosts = ['141.61.54.172', '141.61.54.168']
        row = dict(status='failed', hosts=hosts, tests_started=False, npu_tests_run=False,
            failed_stage='preflight_occupancy', reason='devices_busy_or_unknown_no_test_started')
        validate_idle_wait_retry(row, hosts)
        with self.assertRaisesRegex(AssertionError, 'started'):
            validate_idle_wait_retry(dict(row, tests_started=True), hosts)
        with self.assertRaisesRegex(AssertionError, 'effects'):
            validate_idle_wait_retry(dict(row, nodes=[dict(status='running')]), hosts)

    def test_stable_idle_resets_on_busy_or_unknown(self):
        safe = [dict(status='passed', safe_to_use=True)] * 2
        busy = [dict(status='passed', safe_to_use=True), dict(status='passed', safe_to_use=False)]
        unknown = [dict(status='failed'), dict(status='passed', safe_to_use=True)]
        probe = Mock(side_effect=[safe, busy, safe, unknown, safe, safe, safe])
        record = Mock()
        with patch('time.monotonic', return_value=0), patch('time.sleep'):
            self.assertEqual(wait_stable_idle(probe, record), safe)
        self.assertEqual([call.args[1] for call in record.call_args_list], [1, 0, 1, 0, 1, 2, 3])

    def test_stable_idle_timeout_does_not_authorize_launch(self):
        safe = [dict(status='passed', safe_to_use=True)] * 2
        with patch('time.monotonic', side_effect=[0, 601]), patch('time.sleep'):
            with self.assertRaisesRegex(AssertionError, 'no_test_started'):
                wait_stable_idle(lambda:safe, Mock())

    def test_ep16_routes_keep_six_distinct_ranks_and_four_rows_per_expert(self):
        counts = Counter()
        for rank in range(16):
            rows = balanced_routes(rank, 16)
            self.assertEqual(len(rows), 4)
            for row in rows:
                self.assertEqual(len({expert // 6 for expert in row}), 6)
                counts.update(row)
        self.assertEqual(counts, Counter({expert:4 for expert in range(96)}))

    def test_explicit_two_host_business_selects_validated_pair(self):
        state = runpy.run_path(str(Path(__file__).with_name('dispatch_ep64_remote.py')),
            init_globals=dict(WEEKLY93_MODE=True, BUSINESS_TWO_HOSTS=True))
        self.assertEqual(state['HOSTS'], ['141.61.54.220', '141.61.54.216'])
        self.assertEqual(state['WORLD'], 16)
        self.assertFalse(state['COLLECTIVE_ONLY'])

    def test_business_mode_rejects_collective_only(self):
        with self.assertRaises(AssertionError):
            runpy.run_path(str(Path(__file__).with_name('dispatch_ep64_remote.py')),
                init_globals=dict(WEEKLY93_MODE=True, BUSINESS_TWO_HOSTS=True, COLLECTIVE_ONLY=True))

    def fixture(self, root):
        output = root / 'output'
        output.mkdir()
        run_id = 'original-failed-run'
        (output / 'node-owner.json').write_text(json.dumps(dict(run_id=run_id, node_rank=0, torchrun_pid=200)))
        (output / 'node-result.json').write_text(json.dumps(dict(run_id=run_id, node_rank=0, status='failed', forced_kill=False)))
        for rank in range(8):
            (output / ('rank-' + str(rank) + '.json')).write_text(json.dumps(dict(
                run_id=run_id, rank=rank, pid=100 + rank, stage='construct_ep_buffer', samples=[])))
        proc = root / 'proc'
        proc.mkdir()
        return output, run_id, proc

    def test_exit_does_not_claim_previous_cleanup_completed(self):
        with tempfile.TemporaryDirectory() as folder:
            output, run_id, proc = self.fixture(Path(folder))
            row = verify_failed_run_exit(output, run_id, proc)
            self.assertEqual(row['live_owned_pids'], [])
            self.assertEqual(row['previous_cleanup_completed'], 0)

    def test_still_owned_process_blocks_new_probe(self):
        with tempfile.TemporaryDirectory() as folder:
            output, run_id, proc = self.fixture(Path(folder))
            (proc / '100/cwd').mkdir(parents=True)
            (proc / '100/cmdline').write_bytes(run_id.encode())
            with self.assertRaisesRegex(AssertionError, 'still_present'):
                verify_failed_run_exit(output, run_id, proc)

    def test_unreadable_process_identity_blocks_new_probe(self):
        with tempfile.TemporaryDirectory() as folder:
            output, run_id, proc = self.fixture(Path(folder))
            (proc / '100').mkdir()
            with self.assertRaisesRegex(AssertionError, 'unconfirmed'):
                verify_failed_run_exit(output, run_id, proc)

    def test_preworker_retry_accepts_stopped_torchrun_without_rank_effects(self):
        with tempfile.TemporaryDirectory() as folder:
            output, run_id, proc = self.fixture(Path(folder))
            for path in output.glob('rank-*.json'):
                path.unlink()
            self.assertEqual(verify_preworker_exit(output, run_id, proc)['live_owned_pids'], [])

    def test_channel_failure_retry_requires_recorded_group_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            output, run_id, proc = self.fixture(Path(folder))
            for path in output.glob('rank-*.json'):
                row = json.loads(path.read_text())
                row.update(stage='init_communication_groups', error='HcclChannelAcquire failed: 4',
                    cleanup=dict(device_synchronized=True, reference_group_destroyed=True, default_group_destroyed=True))
                path.write_text(json.dumps(row))
            report = verify_failed_run_exit(output, run_id, proc, expected_stage='init_communication_groups')
            self.assertEqual(report['previous_cleanup_completed'], 0)
            path = output / 'rank-0.json'
            row = json.loads(path.read_text())
            row['cleanup']['default_group_destroyed'] = False
            path.write_text(json.dumps(row))
            with self.assertRaises(AssertionError):
                verify_failed_run_exit(output, run_id, proc, expected_stage='init_communication_groups')

    def test_preworker_retry_rejects_rank_effects(self):
        with tempfile.TemporaryDirectory() as folder:
            output, run_id, proc = self.fixture(Path(folder))
            with self.assertRaisesRegex(AssertionError, 'effects'):
                verify_preworker_exit(output, run_id, proc)

    def test_preworker_retry_rejects_live_torchrun(self):
        with tempfile.TemporaryDirectory() as folder:
            output, run_id, proc = self.fixture(Path(folder))
            for path in output.glob('rank-*.json'):
                path.unlink()
            (proc / '200/cwd').mkdir(parents=True)
            (proc / '200/cmdline').write_bytes(run_id.encode())
            with self.assertRaisesRegex(AssertionError, 'still_present'):
                verify_preworker_exit(output, run_id, proc)


if __name__ == '__main__':
    unittest.main()
