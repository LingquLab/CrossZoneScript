"""Read the failed URMA attempt's own receipts and bounded diagnostics."""
from collections import Counter
import json
import os
from pathlib import Path
import sys

node = int(sys.argv[1])
root = Path('/dev/shm/ep32-urmaprobe-4abdd6b8-v2-node' + str(node))
output = root / 'urmaprobe32-run-v2'
state_path = root / 'urmaprobe32-run-v2-state.json'
state = json.loads(state_path.read_text()) if state_path.exists() else dict(status='NOT_STARTED')
stages, failures, partials = Counter(), [], []
progress_records = []
for folder in sorted(output.glob('rank*')):
    progress = folder / 'progress.json'
    if progress.exists():
        row = json.loads(progress.read_text())
        stages[row.get('stage', 'unknown')] += 1
        progress_records.append(dict(rank=folder.name, **row))
    failure = folder / 'failure.json'
    if failure.exists():
        failures.append(dict(rank=folder.name, **json.loads(failure.read_text())))
    partial = folder / 'partial-summary.json'
    if partial.exists():
        partials.append(dict(rank=folder.name, cases=json.loads(partial.read_text())))
log = root / 'logs/urmaprobe32-run-v2.log'
lines = log.read_text(errors='replace').splitlines() if log.exists() else []
errors = [line[:600] for line in lines if any(word in line for word in
          ['Error', 'error:', 'Exception', 'failed:', 'AssertionError', 'signal:', 'Hcomm', 'Hccl'])]
result = dict(node=node, state=state, progress_stages=dict(stages),
              manifest_count=len(list(output.glob('rank*/manifest.json'))),
              completed_ranks=len(list(output.glob('rank*/summary.json'))),
              failure_count=len(failures), failures=failures[:2],
              partial_rank_count=len(partials), partial_cases=partials[0] if partials else None,
              log_bytes=log.stat().st_size if log.exists() else 0,
              error_lines=errors if len(errors) <= 14 else errors[:7] + errors[-7:])
result['progress_records'] = progress_records
if node == 2:
    result['log_head'] = [line[:500] for line in lines[:20]]
    result['log_tail'] = [line[:500] for line in lines[-65:]]
    result['rank21_log'] = [line[:700] for line in lines if '[rank21]' in line][:30]
result['environment'] = {key: os.environ[key] for key in [
    'RANK_TABLE_FILE', 'RANKTABLEFILE', 'HCCL_RANK_TABLE_FILE',
    'HCCL_CONNECT_TIMEOUT', 'HCCL_EXEC_TIMEOUT', 'ASCEND_RT_VISIBLE_DEVICES',
    'ASCEND_VISIBLE_DEVICES', 'ASCEND_DEVICE_ID'] if key in os.environ}
config = Path('/etc/hccl_rootinfo.json')
if config.exists():
    data = json.loads(config.read_text())
    result['hccl_rootinfo'] = dict(rank_count=data.get('rank_count'),
        rank_list_entries=len(data.get('rank_list', [])))
prepare = root / 'prepare.json'
if prepare.exists():
    p = json.loads(prepare.read_text())
    result['prepare'] = {k:p[k] for k in ['status','revision','native_binary_revision',
        'cpu_preflight_exit','inherited_ld_preload'] if k in p}
preflight = root / 'logs/cpu-preflight.log'
if state.get('status') == 'NOT_STARTED' and preflight.exists():
    result['cpu_preflight_tail'] = preflight.read_text(errors='replace').splitlines()[-20:]
startup = []
for path in output.glob('rank*/startup.json'):
    row = json.loads(path.read_text())
    startup.append(dict(rank=path.parent.name, ready_count=len(row['device_ready']),
                        inherited_ld_preload=row.get('inherited_ld_preload')))
result['startup_records'] = startup[:2]
result['startup_record_count'] = len(startup)
result['device_wait_stacks'] = [lines[i:i+20] for i,line in enumerate(lines)
    if line.startswith('Timeout (0:00:45)')][:2]
print(json.dumps(result))
