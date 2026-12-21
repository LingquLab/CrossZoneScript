"""Reconnect to a job-local tmux test session and report its durable final result."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import run_cann922_bs32

CONTROLLER=run_cann922_bs32.REMOTE.replace(
    "RUN='full5-9342d6d-cann922-bs32-i1'",
    "RUN='full5-9342d6d-cann922-bs32-i2'",
)
start=CONTROLLER.index(" # The prior run has priority;")
end=CONTROLLER.index(" stable=None;deadline=",start)
CONTROLLER=CONTROLLER[:start]+CONTROLLER[end:]
CONTROLLER=CONTROLLER.replace(" stable=None;deadline=", " claim.write_text(json.dumps({'run_id':RUN,'phase':'WAITING_IDLE','npu_started':False})+'\\n')\n stable=None;deadline=")
compile(CONTROLLER,'controller','exec')

BOOTSTRAP=r'''
import concurrent.futures,hashlib,json,os,pathlib,shlex,shutil,subprocess,time
JOB='ma-job-4a055577-8d4d-4c2e-a34c-d063605b2f9b'
assert os.environ.get('MA_JOB_NAME')==JOB and os.environ.get('VC_TASK_INDEX')=='0'
BASE=pathlib.Path('/mnt/sfsturbo/tilexr/workspaces/hapi-dhp/runs/20261221_174718_'+JOB)
RUN='full5-9342d6d-cann922-bs32-i2'
CASE=BASE/RUN;CASE.mkdir(exist_ok=True)
CONTROL=CASE/'controller';CONTROL.mkdir(exist_ok=True)
claim=CONTROL/'launch.json';report=CASE/'cluster-result.json'
binary=shutil.which('tmux')
def emit(data):print(json.dumps(data,separators=(',',':')),flush=True)
if not binary:
 emit({'status':'BLOCKED','reason':'tmux unavailable; JupyterLab terminal can run the controller in foreground','npu_started':False});raise SystemExit(2)
tmux=[binary,'-L','megamoe-4a055577']
session='cann922-bs32-i2'
def session_live():
 return subprocess.run(tmux+['has-session','-t','='+session],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5).returncode==0
if not claim.exists():
 # Verify that the interrupted SSH controller and its previously launched rank processes are gone.
 previous=BASE/'full5-99f2e41-cann930-bs32-i3'
 prior=previous/'cluster-result.json'
 prior_status=json.loads(prior.read_text()).get('status') if prior.is_file() else None
 possible=[]
 if prior_status not in ('PASS','FAIL'):
  for p in pathlib.Path('/proc').iterdir():
   if not p.name.isdigit() or int(p.name)==os.getpid():continue
   try:
    cmd=(p/'cmdline').read_bytes().split(b'\0')
    if len(cmd)>=3 and pathlib.Path(os.fsdecode(cmd[0])).name.startswith('python3') and cmd[1]==b'-':possible.append(int(p.name))
   except OSError:pass
  if possible:
   emit({'status':'BLOCKED','reason':'Previous controller may still be active','possible_controller_count':len(possible),'npu_started':False});raise SystemExit(2)
 nodes=[('10.129.106.45',30087),('10.129.107.64',30088),('10.129.107.153',30091),('10.129.108.218',30092),('10.129.105.119',30096),('10.129.105.85',30097),('10.129.105.57',30098),('10.129.110.246',30099)]
 probe="""import json,os,pathlib
assert os.environ.get('MA_JOB_NAME')==JOB and os.environ.get('VC_TASK_INDEX')==str(I)
count=0
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:e=(p/'environ').read_bytes().split(b'\\0')
 except OSError:continue
 if any(x in e for x in [b'TILEXR_TEST_RUN_ID=full5-99f2e41-cann930-bs32-i3',b'TILEXR_TEST_RUN_ID=full5-9342d6d-cann922-bs32-i1']):count+=1
print(json.dumps({'worker':I,'older_test_processes':count}))
"""
 def check(i):
  ip,port=nodes[i]
  args=['python3','-'] if i==0 else ['ssh','-F','/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=accept-new','-p',str(port),'root@'+ip,'python3 -']
  try:
   p=subprocess.run(args,input='JOB='+repr(JOB)+'\nI='+str(i)+'\n'+probe,capture_output=True,text=True,timeout=20)
   rows=[json.loads(x) for x in p.stdout.splitlines() if x.startswith('{"worker"')]
   return rows[-1] if p.returncode==0 and rows else {'worker':i,'unknown':True}
  except (subprocess.TimeoutExpired,ValueError):return {'worker':i,'unknown':True}
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:owners=list(ex.map(check,range(8)))
 if not all(x.get('older_test_processes')==0 for x in owners):
  emit({'status':'BLOCKED','reason':'Previous rank ownership unresolved','workers':owners,'npu_started':False});raise SystemExit(2)
 script=CONTROL/'controller.py'
 script.write_text(CONTROLLER)
 assert hashlib.sha256(script.read_bytes()).hexdigest()==hashlib.sha256(CONTROLLER.encode()).hexdigest()
 with claim.open('x') as f:json.dump({'run_id':RUN,'state':'STARTING','prior_status':prior_status,'controller_sha256':hashlib.sha256(script.read_bytes()).hexdigest()},f)
 command='python3 -u '+shlex.quote(str(script))+' > '+shlex.quote(str(CONTROL/'controller.log'))+' 2>&1'
 p=subprocess.run(tmux+['new-session','-d','-s',session,command],capture_output=True,text=True,timeout=10)
 if p.returncode:
  emit({'status':'BLOCKED','reason':'Could not start tmux controller','npu_started':False});raise SystemExit(2)
while True:
 if report.exists():
  try:data=json.loads(report.read_text())
  except ValueError:time.sleep(1);continue
  emit({k:data[k] for k in ['run_id','revision','status','npu_started','idle_stable_seconds','npu_window_seconds','nodes','post_idle','verify','benchmark','error','setup'] if k in data})
  raise SystemExit(0 if data.get('status')=='PASS' else 1)
 if not session_live():
  emit({'status':'UNKNOWN','reason':'Controller session exited without final report','run_id':RUN});raise SystemExit(2)
 time.sleep(3)
'''

def main():
    remote='CONTROLLER='+repr(CONTROLLER)+'\n'+BOOTSTRAP
    compile(remote,'bootstrap','exec')
    ssh=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    with tempfile.TemporaryDirectory() as tmp:
        cfg=Path(tmp)/'ssh-config';cfg.write_text('')
        args=[str(ssh),'-F',str(cfg),'-T','-o','ProxyCommand=none','-o','ProxyJump=none','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=3','-o','StrictHostKeyChecking=accept-new','-i','C:/Users/d00943142/.ssh/public_huabei3_fp8.pem','-p','31139','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
        for attempt in range(4):
            try:
                p=subprocess.run(args,input=remote,capture_output=True,text=True,timeout=1450)
                output=[line for line in p.stdout.splitlines() if line.startswith('{')]
                if output:
                    print(output[-1])
                    if p.returncode:print(output[-1][:3000],file=sys.stderr)
                    return p.returncode
            except subprocess.TimeoutExpired:pass
            if attempt<3:time.sleep(10*(attempt+1))
        print(json.dumps({'status':'UNKNOWN','reason':'Gateway connection unavailable or interrupted; remote checkpoint required','run_id':'full5-9342d6d-cann922-bs32-i2'}),file=sys.stderr)
        return 1

if __name__=='__main__':raise SystemExit(main())
