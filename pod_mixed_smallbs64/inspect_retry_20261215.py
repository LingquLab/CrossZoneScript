"""Read the new attempt's saved state and exact task processes; never relaunch."""
import json
from pathlib import Path
import retry_20261215 as retry
from prepare import WORK,jump

TASK='smallbs64-b32-c32-new-two-hour-retry-20261215'

def main():
 out=dict(read_only=True,test_relaunched=False,pc_saved={})
 for name in ['authorization.json','mixed-offline-state.json','mixed-campaign-result.json']:
  p=WORK/name
  if p.is_file():out['pc_saved'][name]=json.loads(p.read_text(encoding='utf-8'))
 runs=next((p for p in Path(__file__).resolve().parents if p.name=='runs'),None)
 if runs:
  p=runs/TASK/'1/execution/stderr.log'
  out['execution_stderr_tail']=p.read_bytes()[-4000:].decode(errors='replace') if p.is_file() else None
 probe='''import json,pathlib
root=pathlib.Path(ROOT_VALUE)/'runtime';active=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:
  args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
  if any(str(root/name) in args for name in ['worker.py','launch.py','lease.py']):active.append(int(p.name))
 except OSError:pass
print(json.dumps(dict(active_task_processes=active)))
'''.replace('ROOT_VALUE',repr(retry.cfg.ROOT))
 code='''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,pathlib,subprocess
root=pathlib.Path(MIX_ROOT);out={}
for name in ['two-hour-campaign-once.json','offline-state.json','benchmark-state.json']:
 p=root/name
 if p.is_file():out[name]=json.loads(p.read_text())
controllers=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal():continue
 try:args=(p/'cmdline').read_bytes().decode(errors='replace').split(chr(0))
 except OSError:continue
 if str(root/'runtime/campaign_server.py') in args:controllers.append(int(p.name))
def one(host):
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=PROCESS_PROBE,capture_output=True,text=True,timeout=25)
 if p.returncode:return dict(host=host,query_failed=True,error=p.stderr[-700:])
 return dict(host=host,**json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,HOSTS_VALUE))
out.update(observed_at_utc=datetime.now(timezone.utc).isoformat(),active_controllers=controllers,nodes=nodes)
print(json.dumps(out))
'''.replace('MIX_ROOT',repr(retry.cfg.ROOT)).replace('PROCESS_PROBE',repr(probe)).replace('HOSTS_VALUE',repr(retry.prepare.TARGET_HOSTS))
 out['saved']=jump(code,45)
 WORK.mkdir(parents=True,exist_ok=True)
 (WORK/'retry-diagnostics.json').write_text(json.dumps(out,indent=2),encoding='utf-8')
 payload=json.dumps(out);assert len(payload.encode())<60000
 print(payload)

if __name__=='__main__':main()
