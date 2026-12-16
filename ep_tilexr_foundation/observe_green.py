"""Observe the existing attempt; harvest or diagnose only after it ends."""
import json
from pathlib import Path
import runpy
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ep16_smoke'))
from auth import run_jump

remote = '''import json,time
from pathlib import Path
root=Path('/dev/shm/ep-tilexr-foundation-controller-4abdd6b8-v1')
p=root/'result.json'
if p.exists():
 r=json.loads(p.read_text());print(json.dumps(dict(terminal=True,phase=r['phase'],status=r.get('status'),npu_started=r.get('npu_started'))))
else:
 p=root/'status.json'
 r=json.loads(p.read_text()) if p.exists() else dict(phase='PREPARING',npu_started=False)
 print(json.dumps(dict(terminal=False,phase=r['phase'],npu_started=r.get('npu_started'),status_age_seconds=round(time.time()-p.stat().st_mtime,1) if p.exists() else None)))
'''
state = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=25))
if state['terminal']:
    entry = 'harvest_green.py' if state['status'] == 'PASS' else 'diagnose_green.py'
    runpy.run_path(str(Path(__file__).parent / entry),run_name='__main__')
else:
    print(json.dumps(dict(task='ep16-tilexr-foundation', read_only=True, benchmark_replayed=False, **state)))
