"""Read saved comparison progress without launching tests."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,subprocess,time
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/fixed-diagrepeat512-v1')
p=root/'receipt.json'
r={'receipt_exists':p.exists(),'checked_at':time.time()}
if p.exists():
 for retry in range(3):
  try:d=json.loads(p.read_text());break
  except ValueError:
   if retry==2:raise
   time.sleep(0.1)
 r.update({k:d.get(k) for k in ['status','stage','previous_v8_status','error','stopped_for_occupancy','stopped_for_profiler','stopped_for_interference','neighbor_cleanup']})
 r['cases']=[]
 for repeat,case in enumerate(d.get('cases',[])):
  row={k:case.get(k) for k in ['variant','batch','status','exit_code','elapsed_seconds','correctness','performance','slowest_rank_mean_us','posttest_idle','occupancy_samples','external_interference','error'] if k in case}
  if case.get('status')=='RUNNING':
   row['elapsed_now']=round(time.time()-case['started'],1)
   if case.get('pid'):
    q=subprocess.run(['ps','-p',str(case['pid']),'-o','stat=,etime='],capture_output=True,text=True,timeout=5)
    row['process_state']=q.stdout.strip() or 'absent'
   case_root=root/(case['variant']+'-bs'+str(case['batch'])+'-m512-diagrepeat512-v1-r'+str(repeat))
   phases={}
   for log in case_root.glob('output/*/case_00000/normal/progress_rank_*.jsonl'):
    lines=log.read_text(errors='replace').splitlines()
    if lines:
     try:last=json.loads(lines[-1]);phase=last.get('phase','unknown');phases[phase]=phases.get(phase,0)+1
     except ValueError:pass
   row['rank_phases']=phases
  r['cases'].append(row)
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=60)
if p.returncode:raise RuntimeError(p.stderr[-400:])
print(p.stdout.strip())
