"""蓝区检查双机启动边界及完整结果验收；不声称覆盖 NPU 实机通信。"""
import copy
import contextlib
import io
import json
from pathlib import Path
import shlex
import tempfile
import types
import unittest
from unittest.mock import patch

import torch_npu_allreduce_16p as controller


class AllReduceTests(unittest.TestCase):
    def setUp(self):
        self.nodes = [dict(exit_code=0), dict(exit_code=0)]
        self.records = [dict(rank=rank, local_rank=rank % 8, hostname='node-' + str(rank // 8),
                             world_size=16, status='passed', cleanup='completed',
                             checks=[dict(elements=size, iteration=i, expected=136 * (i + 1),
                                          first_value=136 * (i + 1), passed=True)
                                     for size in (1, 1024, 65536) for i in range(3)]) for rank in range(16)]

    def test_complete_results(self):
        self.assertTrue(controller.accepted(self.records, self.nodes))

    def test_missing_or_duplicate_ranks_rejected(self):
        self.assertFalse(controller.accepted(self.records[:-1], self.nodes))
        self.records[-1] = copy.deepcopy(self.records[0])
        self.assertFalse(controller.accepted(self.records, self.nodes))

    def test_incomplete_or_wrong_results_rejected(self):
        for changes in (dict(first_value=0), dict(expected=0), dict(passed=False), dict(elements=2)):
            with self.subTest(changes=changes):
                records = copy.deepcopy(self.records)
                records[0]['checks'][0].update(changes)
                self.assertFalse(controller.accepted(records, self.nodes))
        self.records[0]['checks'][-1] = self.records[0]['checks'][0]
        self.assertFalse(controller.accepted(self.records, self.nodes))

    def test_failed_process_or_cleanup_rejected(self):
        self.assertFalse(controller.accepted(self.records, [dict(exit_code=1), dict(exit_code=0)]))
        self.records[0]['cleanup'] = 'failed'
        self.assertFalse(controller.accepted(self.records, self.nodes))

    def test_two_hosts_required(self):
        for record in self.records:
            record['hostname'] = 'one-host'
        self.assertFalse(controller.accepted(self.records, self.nodes))

    def test_remote_command_launches_torchrun_without_node_ssh(self):
        for node_rank in (0, 1):
            command = controller.launch_command('/tmp/worker', '/tmp/rank.py', '/tmp/results', node_rank, 29711, None)
            shell = shlex.split(command)
            self.assertEqual(shell[:2], ['bash', '-lc'])
            argv = shlex.split(shell[2])
            self.assertNotIn('ssh', argv)
            self.assertIn('--nnodes=2', argv)
            self.assertIn('--nproc-per-node=8', argv)
            self.assertIn('--node-rank=' + str(node_rank), argv)
            self.assertIn('--master-port=29711', argv)
            self.assertNotIn('HCCL_OP_EXPANSION_MODE=AIV', argv)
        source = Path(__file__).with_name('torch_npu_allreduce_rank.py').read_text(encoding='utf-8')
        compile(source, '<rank>', 'exec')
        self.assertNotIn('import subprocess', source)
        self.assertNotIn('all_gather', source)
        self.assertIn('dist.all_reduce(', source)

    def test_trace_is_explicit_and_preserves_existing_audit(self):
        normal = controller.launch_command('/tmp/worker', '/tmp/rank.py', '/tmp/results', 0, 29711, None)
        self.assertNotIn('LD_AUDIT', normal)
        traced = controller.launch_command('/tmp/worker', '/tmp/rank.py', '/tmp/results', 0, 29711, None, '/tmp/trace.so')
        self.assertIn('LD_AUDIT=/tmp/trace.so"${LD_AUDIT:+:${LD_AUDIT}}"', shlex.split(traced)[2])

    def single_records(self):
        records = copy.deepcopy(self.records[:8])
        for record in records:
            record['world_size'] = 8
            for check in record['checks']:
                check['expected'] = check['first_value'] = 36 * (check['iteration'] + 1)
        return records

    def test_single_host_acceptance_rejects_wrong_sum_and_missing_rank(self):
        records = self.single_records()
        self.assertTrue(controller.accepted(records, self.nodes[:1], 1))
        self.assertFalse(controller.accepted(records[:-1], self.nodes[:1], 1))
        records[0]['checks'][0].update(expected=136, first_value=136)
        self.assertFalse(controller.accepted(records, self.nodes[:1], 1))

    def test_single_node_main_never_contacts_second_host(self):
        records = self.single_records()

        def remote(name, source, **kwargs):
            self.assertEqual(name, 'ma-0')
            if source.startswith('PEER='):
                self.assertTrue(source.startswith('PEER=None\n'))
                compile(source, '<preflight>', 'exec')
                return dict(ready=True, boot_id='one-host')
            if 'p.write_bytes' in source:
                compile(source, '<install>', 'exec')
                return dict(ready=True)
            if 'records=[json.loads' in source:
                compile(source, '<collect>', 'exec')
                return dict(records=records)
            return dict(all_idle=True)

        with tempfile.TemporaryDirectory() as directory, \
                patch.object(controller.host, 'PC_ROOT', Path(directory)), \
                patch.object(controller.host, 'CAPTURE_DIR', None), \
                patch.object(controller.host, 'remote', side_effect=remote), \
                patch.object(controller.subprocess, 'run', return_value=types.SimpleNamespace(returncode=0)) as launch, \
                patch('sys.argv', ['allreduce', '--hosts', 'ma-0']), \
                contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(controller.main(), 0)
            result = json.loads(stream.getvalue())
            self.assertEqual(result['world_size'], 8)
            self.assertEqual(result['hosts'], ['ma-0'])
            self.assertTrue(result['allreduce_passed'])
            self.assertEqual(launch.call_count, 1)
            argv = launch.call_args.args[0]
            self.assertEqual(argv[-2], 'ma-0')
            self.assertIn('--nnodes=1', argv[-1])
            self.assertIn('--master-addr=127.0.0.1', argv[-1])
            self.assertNotIn('ma-1', argv[-1])


if __name__ == '__main__':
    unittest.main()
