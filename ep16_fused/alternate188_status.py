"""Read current host188 case status without starting any test."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,subprocess,time
root=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host188-v2/bs512-noprof-v3');p=root/'receipt.json';r={'read_only':True,'receipt_exists':p.exists(),'checked_at':time.time()}
if p.exists():
 s=json.loads(p.read_text());r.update(s);r['elapsed_now']=round(time.time()-s['started'],1)
 if s.get('pid'):
  q=subprocess.run(['ps','-p',str(s['pid']),'-o','stat=,etime='],capture_output=True,text=True,timeout=5);r['process_state']=q.stdout.strip() or 'absent'
 phases={}
 for f in root.glob('output/*/case_00000/normal/progress_rank_*.jsonl'):
  try:lines=f.read_text().splitlines();v=json.loads(lines[-1]);phase=v.get('phase','unknown');phases[phase]=phases.get(phase,0)+1
  except (ValueError,IndexError):pass
 r['rank_phases']=phases;r['logs']={}
 for n in ('stdout.log','stderr.log'):
  f=root/n
  if f.exists():r['logs'][n]={'bytes':f.stat().st_size,'mtime':f.stat().st_mtime}
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=60)
if p.returncode:raise RuntimeError(p.stderr[-500:])
print(p.stdout.strip())
