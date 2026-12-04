"""验证已保存的基础 HCCL rank 结果，允许仅由节点回执绑定的历史记录。"""


def validate_saved_ranks(rows, node_index, world):
    expected = set(range(node_index * 8, (node_index + 1) * 8))
    assert len(rows) == 8 and {row['rank'] for row in rows} == expected, 'missing_or_duplicate_saved_rank'
    for row in rows:
        assert row['world'] == world and row['payload_bytes'] == 2304, 'saved_collective_context_mismatch'
        assert row['status'] == 'passed' and row['stage'] == 'completed', 'saved_rank_not_passed'
        assert row['correctness_passed'] and row['default_all_gather_passed'], 'saved_default_collective_not_passed'
        assert row['reference_all_gather_passed'] and row['reference_all_gather_object_passed'], 'saved_reference_collective_not_passed'
        assert row['business_modules_loaded'] == [], 'saved_probe_imported_business_modules'
        assert row['cleanup_completed'], 'saved_rank_cleanup_unconfirmed'
        assert all(row['cleanup'].get(key) is True for key in ('device_synchronized', 'reference_destroyed', 'default_destroyed')), 'saved_cleanup_steps_incomplete'
    return len(rows)
