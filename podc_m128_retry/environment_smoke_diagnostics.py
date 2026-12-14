"""Recover saved m128 results and prove controller/worker state after lost SSH."""
from pathlib import Path
from datetime import datetime,timezone
import json,subprocess
from prepare import ROOT,WORK

NODE=r'''import json,pathlib
root=pathlib.Path(ROOT_VALUE);run=RUN_VALUE;node=NODE_VALUE;active=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:
  argv=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if any(str(root/n) in argv for n in ['worker.py','launch.py','lease.py']):active.append(dict(pid=int(p.name),process=(p/'comm').read_text().strip()))
 except OSError:pass
out=dict(active_task_processes=active)
if run:
 code="import pathlib,json;root=pathlib.Path("+repr(str(root))+" )/'results'/"+repr(run)+";rows=[]\nfor rank in range("+str(node*8)+","+str((node+1)*8)+"):\n p=root/('rank'+format(rank,'04d')+'.json')\n if p.is_file():\n  r=json.loads(p.read_text());rows.append(dict(rank=r['rank'],stage=r['stage'],pass_=r['pass_'],error_type=r.get('error_type'),error=(r.get('error') or '')[-900:] if rank%8<2 else None,valid_rounds=len(r.get('durations_us',[]))))\np=root/('node"+str(node)+"-exit.json');print(json.dumps(dict(rows=rows,exit=json.loads(p.read_text()) if p.is_file() else None)))"
 import subprocess
 p=subprocess.run(['docker','exec','deepep_test','python3','-B','-c',code],capture_output=True,text=True,timeout=15)
 out['container']=json.loads(p.stdout) if p.returncode==0 else dict(query_failed=True,exit_code=p.returncode)
print(json.dumps(out))
'''

REMOTE=r'''import pathlib,json,os,subprocess
from concurrent.futures import ThreadPoolExecutor
root=pathlib.Path(ROOT_VALUE);out={};run=None
for name in ['offline-state.json','environment-smoke-state.json']:
 p=root/name
 if p.is_file():
  state=json.loads(p.read_text())
  if name=='environment-smoke-state.json':
   run=state.get('run_id')
   if 'case' in state:state['case'].pop('round_max_us',None)
  else:state={k:state[k] for k in ['stage','pass_','commit','world','observed_at_utc','error_type','error'] if k in state}
  out[name]=state
p=root/'resource-polls.json'
if p.is_file():out['last_resource_polls']=json.loads(p.read_text())[-3:]
lock=pathlib.Path('/tmp/podc-m128-environment-smoke-948612e9.lock');holders=[]
if lock.is_file():
 s=lock.stat()
 for line in pathlib.Path('/proc/locks').read_text().splitlines():
  fields=line.split()
  if len(fields)<6 or fields[1]=='->':continue
  identity=fields[5].split(':')
  if len(identity)==3 and int(identity[0],16)==os.major(s.st_dev) and int(identity[1],16)==os.minor(s.st_dev) and int(identity[2])==s.st_ino:
   pid=int(fields[4]);proc=pathlib.Path('/proc')/str(pid);holders.append(dict(pid=pid,live=proc.is_dir(),process=(proc/'comm').read_text().strip() if proc.is_dir() else None))
out['controller_lock_holders']=holders
node_source=NODE_SOURCE
hosts=['7.248.102.'+str(i) for i in range(57,65)]
def one(item):
 node,host=item;source=node_source.replace('ROOT_VALUE',repr(str(root))).replace('RUN_VALUE',repr(run)).replace('NODE_VALUE',str(node))
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=source,capture_output=True,text=True,timeout=30)
  return dict(host=host,evidence=json.loads(p.stdout)) if p.returncode==0 else dict(host=host,query_failed=True,exit_code=p.returncode)
 except (ValueError,subprocess.TimeoutExpired) as exc:return dict(host=host,query_failed=True,error_type=type(exc).__name__)
with ThreadPoolExecutor(max_workers=8) as pool:out['nodes']=list(pool.map(one,enumerate(hosts)))
print(json.dumps(out))
'''


def remote_source():return REMOTE.replace('ROOT_VALUE',repr(ROOT),1).replace('NODE_SOURCE',repr(NODE))


def main():
 out=dict(stage='m128_saved_state_after_ssh_disconnect',read_only=True,test_relaunched=False,observed_at_utc=datetime.now(timezone.utc).isoformat())
 p=WORK/'offline-state.json'
 if p.is_file():
  state=json.loads(p.read_text(encoding='utf-8'));out['pc_offline_state']={k:state[k] for k in ['stage','pass_','commit','world','observed_at_utc','error_type','error'] if k in state}
 import os,shutil
 candidate=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 try:
  p=subprocess.run([str(candidate) if candidate.is_file() else shutil.which('ssh'),'-T','-o','BatchMode=yes','-o','ConnectTimeout=8','-p','8120','root@7.221.134.132','python3 -B -'],input=remote_source(),capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=55)
  out['bastion_query_exit_code']=p.returncode
  if p.returncode==0:out['saved']=json.loads(p.stdout)
  else:out['bastion_query_error']=p.stderr[-600:]
 except (ValueError,subprocess.TimeoutExpired) as exc:out.update(query_error_type=type(exc).__name__)
 WORK.mkdir(parents=True,exist_ok=True);(WORK/'environment-smoke-recovery.json').write_text(json.dumps(out,indent=2),encoding='utf-8')
 payload=json.dumps(out);assert len(payload.encode())<60000
 if out.get('bastion_query_exit_code')!=0:raise RuntimeError('Read-only recovery could not reach bastion: '+str(out.get('bastion_query_error',out.get('query_error_type')))[-600:])
 print(payload);return 0

if __name__=='__main__':raise SystemExit(main())
