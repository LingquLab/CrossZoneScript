"""验证性能汇总口径及不完整采样的拒绝行为，不替代 NPU 测试。"""
import copy
import unittest
from aggregate_clock import aggregate


def fixture():
    nodes = []
    for node in range(8):
        ranks = []
        for rank in range(node * 8, node * 8 + 8):
            samples = []
            for iteration in range(2):
                for mode in ('zero_deadline', 'calibration', 'complete_api'):
                    samples.append(dict(mode=mode, phase='measured', iteration=iteration,
                        device_event_us=rank + 1 + iteration * 100, host_complete_us=rank + 201 + iteration * 100,
                        alignment=dict(release_skew_cycles=1000 + iteration * 2000, error_bound_cycles=1000 + rank)))
            ranks.append(dict(rank=rank, status='passed', cleanup_completed=True, samples=samples, cold_setup_host_us=rank))
        nodes.append(dict(ranks=ranks))
    return nodes


class AggregationTests(unittest.TestCase):
    def test_round_maxima_precede_statistics(self):
        result = aggregate(fixture(), iterations=2)
        self.assertEqual(result['per_iteration_max_us']['calibration'], [64, 164])
        self.assertEqual(result['metrics']['calibration_us'], dict(median=114, min=64, max=164))
        self.assertEqual(result['metrics']['release_skew_us'], dict(median=2, min=1, max=3))
        self.assertEqual(result['measured_samples'], 384)

    def test_missing_rank_rejected(self):
        nodes = fixture()
        nodes[-1]['ranks'].pop()
        with self.assertRaisesRegex(AssertionError, 'incomplete_or_duplicate_ranks'):
            aggregate(nodes, iterations=2)

    def test_duplicate_iteration_rejected(self):
        nodes = fixture()
        samples = nodes[0]['ranks'][0]['samples']
        samples[-1] = copy.deepcopy(samples[-2])
        with self.assertRaisesRegex(AssertionError, 'duplicate_or_missing_samples'):
            aggregate(nodes, iterations=2)


if __name__ == '__main__':
    unittest.main()
