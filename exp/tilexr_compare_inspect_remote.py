"""只读确认固定候选的构建回执及相关进程，不重复构建或测试。"""
import json
from pathlib import Path
import re


def main(options):
    assert set(options) == {'action', 'commit'} and options['action'] == 'inspect-prepare'
    commit = options['commit']
    assert re.fullmatch(r'[0-9a-f]{40}', commit)
    root = Path('/home/c00996840/ai/exp')
    base = root / '.exp-validation' / ('tilexr-' + commit[:12])
    receipt = base / 'prepare-result.json'
    report = dict(status='passed', action='inspect_prepare_remote', commit=commit, read_only=True,
                  inspection_complete=True, candidate_root=str(base), candidate_exists=base.exists(),
                  saved_receipt_found=receipt.is_file(), tests_restarted=False, processes_terminated=False,
                  npu_tests_run=False)
    if receipt.is_file():
        saved = json.loads(receipt.read_text())
        assert saved['commit'] == commit, 'saved_candidate_mismatch'
        report['saved_prepare'] = {key: saved[key] for key in ('status', 'stage', 'reason', 'error_type',
            'clock_binary_sha256', 'backend_binary_sha256', 'log', 'forced_kill', 'owned_process_terminated') if key in saved}
        report['error_excerpt'] = saved.get('error_excerpt', [])[:3]
    processes = []
    for directory in Path('/proc').iterdir():
        if not directory.name.isdecimal():
            continue
        try:
            command = (directory / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
            if str(base) in command and any(word in command for word in ('build.py', 'setup.py', 'cc1plus', 'ninja', 'compare_bench.py', 'run_node.py')):
                processes.append(dict(pid=int(directory.name), process_name=(directory / 'comm').read_text().strip()[:60]))
        except (FileNotFoundError, ProcessLookupError):
            continue
    report['matching_candidate_processes'] = processes
    return report


print(json.dumps(main(OPTIONS)))
