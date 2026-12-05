"""只读恢复 TileXR 准备阶段的保存回执，不重跑克隆、构建或 NPU 测试。"""
import argparse
import json
from pathlib import Path
import re


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, required=True)
    args = parser.parse_args()
    options = json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(options) == {'commit'} and re.fullmatch(r'[0-9a-f]{40}', options['commit'])
    path = Path.cwd() / 'run/scripts' / ('tilexr-prepare-' + options['commit'][:12] + '-result.json')
    if not path.is_file():
        print(json.dumps(dict(status='passed', action='inspect_saved_prepare', read_only=True,
                              inspection_complete=True, saved_receipt_found=False, expected_receipt=str(path),
                              commit=options['commit'], tests_restarted=False, processes_terminated=False)))
        return
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert saved['commit'] == options['commit'], 'saved_prepare_commit_mismatch'
    keys = ('phase', 'stage', 'reason', 'error_type', 'error_excerpt', 'commit', 'candidate_root',
            'source', 'npu_tests_run', 'device_jit_validated', 'full_package_built', 'host',
            'ssh_exit_code', 'log', 'final_log', 'remote_completion_unconfirmed',
            'owned_process_terminated', 'forced_kill', 'clock_binary_sha256', 'backend_binary_sha256')
    details = {key: saved[key] for key in keys if key in saved}
    if 'error_excerpt' in details:
        details['error_excerpt'] = [str(line)[:280] for line in details['error_excerpt'][:3]]
    print(json.dumps(dict(status='passed', action='inspect_saved_prepare', read_only=True,
                          inspection_complete=True, saved_receipt_found=True, saved_status=saved['status'], details=details,
                          tests_restarted=False, processes_terminated=False)))


if __name__ == '__main__':
    main()
