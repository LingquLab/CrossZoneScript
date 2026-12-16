"""Read the MEM layout attempt's exact startup logs and completed cases."""
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

node = int(sys.argv[1])
control = Path('/dev/shm/ep-tilexr-foundation-control-4abdd6b8-v1-node' + str(node))
log = control / 'supervisor.log'
result = dict(node=node, supervisor_tail=[line[:500] for line in log.read_text(errors='replace').splitlines()[-18:]] if log.exists() else [])
code = '''from collections import Counter
import json
from pathlib import Path
root=Path('/dev/shm/ep-tilexr-foundation-4abdd6b8-v1-nodeNODE')
output=root/'foundation-run-v1'
state=root/'foundation-run-v1-state.json'
progress=[];failures=[];partial=[]
for p in sorted(output.glob('rank*')):
 if (p/'progress.json').exists():progress.append(dict(rank=p.name,**json.loads((p/'progress.json').read_text())))
 if (p/'failure.json').exists():failures.append(dict(rank=p.name,**json.loads((p/'failure.json').read_text())))
 if (p/'partial-summary.json').exists():partial.append(json.loads((p/'partial-summary.json').read_text()))
log=root/'logs/foundation-run-v1.log'
lines=log.read_text(errors='replace').splitlines() if log.exists() else []
errors=[s[:600] for s in lines if any(w in s for w in ['Error','failed','Traceback','error:', 'AssertionError'])]
print(json.dumps(dict(state=json.loads(state.read_text()) if state.exists() else dict(status='NOT_STARTED'),
 progress=progress,failures=failures[:2],completed_ranks=len(list(output.glob('rank*/summary.json'))),
 partial_rank_count=len(partial),partial_case_counts=[len(p) for p in partial],partial_summary=partial[0] if partial else [],
 error_lines=errors[:8]+errors[-8:] if len(errors)>16 else errors,
 log_tail=lines[-20:] if errors else [],log_bytes=log.stat().st_size if log.exists() else 0)))
'''.replace('NODE', str(node))
r = subprocess.run(['docker','exec','-i','deepep_test','/usr/local/python3.12.13/bin/python3','-'],
                   input=code, capture_output=True, text=True, timeout=20)
assert r.returncode == 0, 'Layout result reader failed on node ' + str(node)
result.update(json.loads(r.stdout))
print(json.dumps(result))
