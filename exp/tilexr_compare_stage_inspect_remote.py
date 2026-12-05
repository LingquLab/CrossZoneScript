"""读取单机或双机失败回执和限定错误摘录，不启动或结束进程。"""
import json
from pathlib import Path
import re

commit = OPTIONS['commit']
assert re.fullmatch(r'[0-9a-f]{40}', commit)
stage = OPTIONS['action'].removeprefix('inspect-')
assert stage in ('single-host', 'two-host')
mode = 'reuse' if OPTIONS.get('reuse', False) else 'fresh'
root = Path('/home/c00996840/ai/exp')
receipt = root / 'run/scripts' / ('tilexr-' + stage + '-' + commit[:12] + '-' + mode + '-result.json')
report = dict(status='passed', action='inspect_' + stage, commit=commit, read_only=True,
              inspection_complete=True, receipt_found=receipt.is_file(), tests_restarted=False, processes_terminated=False)
if receipt.is_file():
    saved = json.loads(receipt.read_text())
    assert saved['commit'] == commit
    report['saved'] = {key: saved[key] for key in ('status', 'run_id', 'stage', 'failed_stage', 'reason', 'error_type',
        'tests_started', 'npu_tests_run', 'ranks_reported', 'ranks_passed', 'cleanup_completed', 'forced_kill',
        'cleanup_unconfirmed', 'failed_nodes', 'log_dir', 'error_excerpt', 'postflight') if key in saved}
    folder = Path(saved['log_dir'])
    assert folder.parent == root / 'run/scripts'
    errors = []
    for path in sorted(folder.glob('*.log')):
        for line in path.read_text(errors='replace').splitlines():
            if re.search(r'error:|fatal:|RuntimeError|AssertionError|KeyError|FileNotFoundError|ImportError|ModuleNotFoundError', line) and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I):
                item = dict(file=path.name, message=line[:300])
                if item not in errors:
                    errors.append(item)
    report['errors'] = errors[:4] + errors[-2:] if len(errors) > 6 else errors
    evidence = folder / 'failed-node-evidence.json'
    if evidence.is_file():
        rows = json.loads(evidence.read_text())
        report['nodes'] = [dict(host=row.get('host'), status=row.get('status'),
            error_type=row.get('error_type'), reason=row.get('reason'), owner=row.get('owner'),
            done=row.get('done'), worker_node=row.get('worker_node'),
            rank_failures=[{key:rank[key] for key in ('rank', 'pid', 'stage', 'status', 'error_type', 'error', 'cleanup_completed') if key in rank}
                           for rank in row.get('ranks', []) if rank.get('status') != 'passed'][:2],
            error_excerpt=row.get('error_excerpt')) for row in rows]
print(json.dumps(report))
