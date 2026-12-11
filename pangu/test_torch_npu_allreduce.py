"""蓝区检查双机启动边界及完整结果验收；不声称覆盖 NPU 实机通信。"""
import copy
from pathlib import Path
import shlex
import unittest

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

    def test_trace_is_explicit_and_preserves_existing_preload(self):
        normal = controller.launch_command('/tmp/worker', '/tmp/rank.py', '/tmp/results', 0, 29711, None)
        self.assertNotIn('LD_PRELOAD', normal)
        traced = controller.launch_command('/tmp/worker', '/tmp/rank.py', '/tmp/results', 0, 29711, None, '/tmp/trace.so')
        self.assertIn('LD_PRELOAD=/tmp/trace.so"${LD_PRELOAD:+:${LD_PRELOAD}}"', shlex.split(traced)[2])


if __name__ == '__main__':
    unittest.main()
