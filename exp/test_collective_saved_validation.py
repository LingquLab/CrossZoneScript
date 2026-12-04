"""历史记录可恢复；缺失 rank、未清理或业务模块污染必须拒绝。"""
import unittest
from collective_saved_validation import validate_saved_ranks


def fixture():
    return [dict(rank=rank, world=16, payload_bytes=2304, status='passed', stage='completed',
        correctness_passed=True, default_all_gather_passed=True, reference_all_gather_passed=True,
        reference_all_gather_object_passed=True, business_modules_loaded=[], cleanup_completed=True,
        cleanup=dict(device_synchronized=True, reference_destroyed=True, default_destroyed=True)) for rank in range(8)]


class SavedCollectiveTest(unittest.TestCase):
    def test_legacy_rows_without_run_id_are_validated_by_node_binding(self):
        self.assertEqual(validate_saved_ranks(fixture(), 0, 16), 8)

    def test_duplicate_rank_is_rejected(self):
        rows = fixture()
        rows[-1]['rank'] = 0
        with self.assertRaisesRegex(AssertionError, 'rank'):
            validate_saved_ranks(rows, 0, 16)

    def test_cleanup_failure_is_rejected(self):
        rows = fixture()
        rows[2]['cleanup']['reference_destroyed'] = False
        with self.assertRaisesRegex(AssertionError, 'cleanup'):
            validate_saved_ranks(rows, 0, 16)

    def test_business_import_is_rejected(self):
        rows = fixture()
        rows[4]['business_modules_loaded'] = ['deep_ep']
        with self.assertRaisesRegex(AssertionError, 'business'):
            validate_saved_ranks(rows, 0, 16)


if __name__ == '__main__':
    unittest.main()
