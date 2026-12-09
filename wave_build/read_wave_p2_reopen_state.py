"""Read task/receipt state after Bridge reconnect. Never launch or resume work."""
import json,runpy,sqlite3,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
session=next(p for p in HERE.parents if p.name=='b563aca5-0ce4-4be7-b332-a335815c49c0')
with sqlite3.connect((session/'bridge.sqlite3').as_uri()+'?mode=ro',uri=True,timeout=10) as db:
 tasks={task:[dict(iteration=i,state=s) for i,s in db.execute('SELECT iteration,state FROM tasks WHERE task_id=? ORDER BY iteration',(task,))]
        for task in ('ep16-wave-p2-bs256-tuned-host79','ep16-wave-p2-bs256-stage-profiling-host79')}
 pending=db.execute('SELECT count(*) FROM outbox WHERE sent=0').fetchone()[0]
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json
from pathlib import Path
roots={'tuned':'/root/deepep-build-validation/ep16-wave-p2-tuned-e95287b-host79-bs256-v1','profiling':'/root/deepep-build-validation/ep16-wave-p2-stageprofile-e95287b-host79-bs256-v1'}
rows={}
for name,path in roots.items():
 root=Path(path);p=root/'prepare-receipt.json';prep=json.loads(p.read_text()) if p.is_file() else {}
 p=root/'benchmark-receipt.json';s=json.loads(p.read_text()) if p.is_file() else {}
 a=s.get('active')
 row=dict(root_exists=root.exists(),prepare_status=prep.get('status'),prepare_phase=prep.get('phase'),benchmark=summarize(s,(Path('/proc')/str(a['pid'])).exists() if a else None),summary_exists=(root/'stage-profile-summary.json').is_file())
 if prep.get('status') not in ('PREPARED',None):
  row['prepare_checks']=[{k:r.get(k) for k in ('phase','exit_code')} for r in prep.get('checks',[])]
  row['prepare_errors']=[x[:230] for r in prep.get('checks',[]) for x in r.get('first_errors',[])][:2]
 if name=='profiling':
  row['stage_profile_files']={case:len(list((root/'results'/case).glob('rank-*/bs-256-wave-p2-stage-profile.json'))) for case in ('direct-urma-w32-o6','4x4-urma-w32-o3','reduce8-mem-w32-o6')}
 rows[name]=row
print(json.dumps(rows,separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=(HERE/'compact_wave_receipt.py').read_text()+'\n'+CODE,capture_output=True,text=True,timeout=120)
Path('p2-reopen-state.stdout.log').write_text(q.stdout);Path('p2-reopen-state.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read after reconnect failed; preserve unknown effects and do not replay'
report=dict(read_only=True,device_launch=False,test_reexecuted=False,bridge_tasks=tasks,pending_outbox=pending,saved=json.loads(q.stdout))
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
print(text)
