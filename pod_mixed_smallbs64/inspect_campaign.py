"""Collect saved campaign evidence and finish exact-run cleanup after its fixed deadline."""
import ast
import json
from pathlib import Path
import mixed_config as cfg
from prepare import WORK,jump
_server=ast.parse((Path(__file__).parent/'campaign_server.py').read_text(encoding='utf-8'))
EMERGENCY_CLEANUP=next(ast.literal_eval(n.value) for n in _server.body if isinstance(n,ast.Assign)
    and any(isinstance(t,ast.Name) and t.id=='EMERGENCY_CLEANUP' for t in n.targets))

TASK='smallbs64-b32-c32-bounded-campaign-20261214'

CONTAINER_PROBE=r'''import collections,json,pathlib
root=pathlib.Path(ROOT_VALUE)/'runtime/results'/RUN_VALUE;node=NODE_VALUE
def read(name):
 p=root/name
 return json.loads(p.read_text()) if p.is_file() else None
rows=[row for rank in range(node*8,(node+1)*8) if (row:=read('rank'+format(rank,'04d')+'.json')) is not None]
errors=[dict(rank=r['rank'],stage=r.get('stage'),error_type=r.get('error_type'),error=str(r.get('error',''))[:1400]) for r in rows if r.get('error')]
print(json.dumps(dict(rank_count=len(rows),stage_counts=dict(collections.Counter(r.get('stage') for r in rows)),errors=errors[:2],abort=read('abort-request.json'),exit=read('node'+str(node)+'-exit.json'))))
'''

def source():
 host=r'''import json,os,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE)/'runtime';run=RUN_VALUE;active=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:
  args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if run in args and any(str(root/name) in args for name in ['worker.py','launch.py','lease.py']):active.append(int(p.name))
 except OSError:pass
out=dict(active_task_processes=active,available_bytes=os.statvfs('/home/hzy').f_bavail*os.statvfs('/home/hzy').f_frsize)
p=subprocess.run(['docker','exec','-i',CONTAINER_VALUE,'python3','-B','-'],input=PROBE_VALUE,capture_output=True,text=True,timeout=20)
out['case']=json.loads(p.stdout) if p.returncode==0 else dict(query_failed=True,error=p.stderr[-900:])
if active and CLEANUP_ALLOWED:
 p=subprocess.run(['python3','-B','-'],input=CLEANUP_VALUE,capture_output=True,text=True,timeout=20)
 assert p.returncode==0,p.stderr[-700:]
 out['cleanup']=json.loads(p.stdout)
print(json.dumps(out))
'''
 code=r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,pathlib,subprocess
root=pathlib.Path(MIX_ROOT_VALUE);state=json.loads((root/'benchmark-state.json').read_text());active=state.get('active_case',{});run=active.get('run_id')
deadline=datetime.fromisoformat(state['campaign_deadline_utc']);expired=datetime.now(timezone.utc)>=deadline
controllers=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:
  args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if str(root/'runtime/campaign_server.py') in args:controllers.append(int(p.name))
 except OSError:pass
hosts=state.get('selected_hosts',[])
def one(item):
 node,host=item
 probe=PROBE_CODE.replace('ROOT_VALUE',repr(str(root))).replace('RUN_VALUE',repr(run)).replace('NODE_VALUE',str(node))
 cleanup=CLEANUP_CODE.replace('RUNTIME_ROOT',repr(str(root/'runtime'))).replace('RUN_ID',repr(run))
 code=HOST_CODE.replace('ROOT_VALUE',repr(str(root))).replace('RUN_VALUE',repr(run)).replace('CONTAINER_VALUE',repr(CONTAINERS_VALUE[host])).replace('PROBE_VALUE',repr(probe)).replace('CLEANUP_ALLOWED',repr(expired and not controllers)).replace('CLEANUP_VALUE',repr(cleanup))
 try:
  p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=50);assert p.returncode==0,p.stderr[-1200:]
  return dict(host=host,**json.loads(p.stdout))
 except Exception as exc:return dict(host=host,query_failed=True,error=str(exc)[-1300:])
with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,enumerate(hosts)))
out=dict(stage='saved_mixed_campaign_diagnostics',observed_at_utc=datetime.now(timezone.utc).isoformat(),deadline_reached=expired,test_relaunched=False,active_controllers=controllers,nodes=nodes)
out['state']={k:state.get(k) for k in ['stage','pass_','commits','world','completed_bs','cases','campaign_deadline_utc','resource_wait_timeout_seconds','resource_poll_interval_seconds','resource_wait_used_seconds','selected_groups','selected_hosts','active_case']}
out['attempt_count']=len(state.get('campaign_attempts',[]));out['attempts']=state.get('campaign_attempts',[])[-4:]
print(json.dumps(out))
'''
 return code.replace('MIX_ROOT_VALUE',repr(cfg.ROOT)).replace('PROBE_CODE',repr(CONTAINER_PROBE)).replace('CLEANUP_CODE',repr(EMERGENCY_CLEANUP)).replace('HOST_CODE',repr(host)).replace('CONTAINERS_VALUE',repr(cfg.CONTAINERS))

if __name__=='__main__':
 result=jump(source(),90)
 runs=next((p for p in Path(__file__).resolve().parents if p.name=='runs'),None)
 if runs:
  capture=runs/TASK/'1/execution/stderr.log'
  result['execution_stderr_tail']=capture.read_bytes()[-2000:].decode(errors='replace') if capture.is_file() else None
 (WORK/'mixed-campaign-diagnostics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 payload=json.dumps(result);assert len(payload.encode())<60000
 print(payload)
