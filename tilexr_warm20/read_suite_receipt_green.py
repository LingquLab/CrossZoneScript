"""只读取绿区本机保存的调度回执，不依赖 SSH，也不启动或清理任何进程。"""
import json
from pathlib import Path
import sys

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(folder))
from plan import BASE, REVISION

path = Path(BASE) / 'suite-six-scenarios-v1/state.json'
suite = json.loads(path.read_text(encoding='utf-8'))
assert suite['revision'] == REVISION
keys = ('phase', 'status', 'error', 'error_type', 'npu_started', 'selected', 'ranks_verified',
        'validation_errors', 'cleanup', 'performance_contended', 'cases', 'evidence_saved')
result = dict(read_only=True, remote_commands_executed=False, new_benchmark_started=False,
              revision=REVISION, suite={k: suite[k] for k in keys if k in suite}, cases=[])
for case in suite['cases']:
    row = dict(name=case['name'], status=case['status'], world=case['world'], attempts=case['attempts'],
               result={k: case.get('result', {})[k] for k in keys if k in case.get('result', {})})
    if case['attempts']:
        matches = sorted(Path(BASE).glob(case['name'] + '-*/config.json'), key=lambda p: p.stat().st_mtime, reverse=True)
        if matches and matches[0].stat().st_mtime >= case['attempts'][-1]['started'] - 2:
            config = json.loads(matches[0].read_text(encoding='utf-8'))
            row['config'] = {k: config[k] for k in ('name', 'run_id', 'root', 'nodes')}
    result['cases'].append(row)
result['evidence_saved'] = str(path)
print(json.dumps(result))
