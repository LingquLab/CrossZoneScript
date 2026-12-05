"""验证四机拓扑、路由与双机先决条件，防止跳过未通过组或提前放行。"""
from collections import Counter
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from dispatch_ab_bench import balanced_routes
from weekly93_four_host_groups_remote import GROUPS, summarize_group, validate_two_host_stage


class FourHostGroupsTest(unittest.TestCase):
    def test_groups_cover_disjoint_authorized_four_host_sets(self):
        for group, hosts in GROUPS:
            row = runpy.run_path(str(Path(__file__).with_name('dispatch_ep64_remote.py')),
                init_globals=dict(WEEKLY93_MODE=True, BUSINESS_FOUR_HOSTS=group))
            self.assertEqual(row['HOSTS'], hosts)
            self.assertEqual(row['WORLD'], 32)
            self.assertTrue(row['BUSINESS_SMOKE'])
            self.assertEqual(row['NPU_PORT_RANGE'], '31000-31127')

    def test_four_host_routes_keep_six_peers_and_four_rows_per_expert(self):
        counts = Counter()
        for rank in range(32):
            for row in balanced_routes(rank, 32):
                self.assertEqual(len({expert // 6 for expert in row}), 6)
                counts.update(row)
        self.assertEqual(counts, Counter({expert:4 for expert in range(192)}))

    def test_missing_or_failed_two_host_stage_blocks_four_hosts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(FileNotFoundError):
                validate_two_host_stage(root)
            path = root / 'run/scripts/weekly93-ep16-business-pair12-result-retry1.json'
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(dict(hosts=GROUPS[0][1][:2], status='failed')))
            with self.assertRaisesRegex(AssertionError, 'not_passed'):
                validate_two_host_stage(root)

    def test_incomplete_group_cleanup_blocks_scale_up(self):
        row = dict(status='passed', hosts=GROUPS[0][1], ranks_reported=32, ranks_passed=32,
            cleanup_completed=31, all_32_devices_idle_after=True, rank_stages=['completed'], measured_pair_samples=128)
        self.assertEqual(summarize_group('1234', GROUPS[0][1], row, 0)['status'], 'failed')

    def test_four_host_configuration_does_not_change_default_ep64(self):
        row = runpy.run_path(str(Path(__file__).with_name('dispatch_ep64_remote.py')),
            init_globals=dict(WEEKLY93_MODE=True))
        self.assertEqual(row['WORLD'], 64)
        self.assertFalse(row['BUSINESS_SMOKE'])
        self.assertIsNone(row['NPU_PORT_RANGE'])


if __name__ == '__main__':
    unittest.main()
