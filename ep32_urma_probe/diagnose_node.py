"""Read the failed URMA attempt's own receipts and bounded diagnostics."""
from collections import Counter
import json
from pathlib import Path
import sys

node = int(sys.argv[1])
root = Path('/dev/shm/ep32-urmaprobe-4abdd6b8-v1-node' + str(node))
output = root / 'urmaprobe32-run-v1'
state_path = root / 'urmaprobe32-run-v1-state.json'
state = json.loads(state_path.read_text()) if state_path.exists() else dict(status='NOT_STARTED')
stages, failures, partials = Counter(), [], []
for folder in sorted(output.glob('rank*')):
    progress = folder / 'progress.json'
    if progress.exists():
        stages[json.loads(progress.read_text()).get('stage', 'unknown')] += 1
    failure = folder / 'failure.json'
    if failure.exists():
        failures.append(dict(rank=folder.name, **json.loads(failure.read_text())))
    partial = folder / 'partial-summary.json'
    if partial.exists():
        partials.append(dict(rank=folder.name, cases=json.loads(partial.read_text())))
log = root / 'logs/urmaprobe32-run-v1.log'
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
print(json.dumps(result))
