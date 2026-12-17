"""Initialize each NPU in its own child, matching the benchmark process model."""
import json
import shlex

import controller as transport

CHILD = '''import json,sys,time
device=int(sys.argv[1]);started=time.monotonic()
print(json.dumps(dict(stage='ABBA_PREFLIGHT_DEVICE_BEGIN',device=device)),flush=True)
import torch,torch_npu
torch.npu.set_device(device)
torch.npu.synchronize()
print(json.dumps(dict(stage='ABBA_PREFLIGHT_DEVICE_DONE',device=device,elapsed_s=round(time.monotonic()-started,3))),flush=True)
'''

CHECK = 'child='+repr(CHILD)+'\n'+'''import json,signal,subprocess as sp,sys,time
started=time.monotonic();children=[]
def report(stage,**fields):
 print(json.dumps(dict(stage=stage,elapsed_s=round(time.monotonic()-started,3),**fields)),flush=True)
def interrupted(signum,frame):
 report('ABBA_PREFLIGHT_PARENT_SIGNAL',signal=signum)
 raise SystemExit(128+signum)
signal.signal(signal.SIGTERM,interrupted)
try:
 for device in range(8):
  p=sp.Popen([sys.executable,'-u','-c',child,str(device)],stdin=sp.DEVNULL,stdout=sp.PIPE,stderr=sp.PIPE,text=True)
  children.append((device,p));report('ABBA_PREFLIGHT_CHILD_CREATED',device=device,pid=p.pid)
 deadline=time.monotonic()+180;bad=False
 for device,p in children:
  try:out,err=p.communicate(timeout=max(1,deadline-time.monotonic()))
  except sp.TimeoutExpired:
   report('ABBA_PREFLIGHT_CHILD_TIMEOUT',device=device,pid=p.pid);raise SystemExit(1)
  if out:sys.stdout.write(out);sys.stdout.flush()
  if err:sys.stderr.write(err);sys.stderr.flush()
  report('ABBA_PREFLIGHT_CHILD_EXIT',device=device,pid=p.pid,return_code=p.returncode)
  bad=bad or p.returncode!=0
 if bad:raise SystemExit(1)
 report('ABBA_PREFLIGHT_OK',devices=8)
finally:
 # Only Popen children created above are eligible for termination/reaping.
 for device,p in children:
  if p.poll() is None:p.terminate()
 for device,p in children:
  if p.poll() is None:
   try:p.wait(timeout=5)
   except sp.TimeoutExpired:p.kill();p.wait(timeout=5)
'''


def preflight(node, *, recipe, report):
    destination=report/f'device-preflight-parallel03-node{node}.log'
    assert not destination.exists(),'PREFLIGHT_ATTEMPT_NOT_REPLAYED'
    verify="import hashlib,json,pathlib;p=pathlib.Path("+repr(str(recipe))+");plan=json.loads((p/'benchmark-plan.json').read_text());assert all(hashlib.sha256((p/name).read_bytes()).hexdigest()==digest for name,digest in plan['generated'].items())"
    program='set -eo pipefail\nsource '+shlex.quote(str(recipe/'run-env.sh'))+'\n'
    program+='python3 -u -c '+shlex.quote(CHECK)+'\n'
    command='set -e\nexec 9>/home/cyj/combine32-compare/eight-npu.lock\nflock -n 9\n'
    command+='python3 -c '+shlex.quote(verify)+'\n'
    command+=shlex.join(['timeout','-k','20s','210s','bash',str(recipe/'run-image-pushonly1217.sh'),'/bin/bash','-c',program])
    code,out,err=transport.remote(node,command,timeout=245)
    destination.write_text(out+'\n'+err)
    rows=[json.loads(line) for line in out.splitlines() if line.startswith('{')]
    stages=[row for row in rows if row.get('stage','').startswith('ABBA_PREFLIGHT_')]
    cleanups=[row['image_cleanup'] for row in rows if 'image_cleanup' in row]
    completed=[row['device'] for row in stages if row.get('stage')=='ABBA_PREFLIGHT_DEVICE_DONE']
    exited=[row for row in stages if row.get('stage')=='ABBA_PREFLIGHT_CHILD_EXIT']
    passed=code==0 and sorted(completed)==list(range(8)) and len(exited)==8 and all(row['return_code']==0 for row in exited)
    passed=passed and any(row.get('stage')=='ABBA_PREFLIGHT_OK' for row in stages)
    passed=passed and len(cleanups)==1 and cleanups[0]['after']==0 and not cleanups[0].get('lazy_detached',0) and not cleanups[0].get('retain_directory',False)
    errors=[line[:250] for line in (out+'\n'+err).splitlines() if any(word in line for word in ('RuntimeError:','Error:','507033'))][:4]
    return dict(node=node,status='PASS' if passed else 'FAIL',exit_code=code,
        completed_devices=len(completed),child_exits=[dict(device=row['device'],return_code=row['return_code']) for row in exited],
        last_stage=stages[-1] if stages else None,errors=errors,
        cleanup=[{key:row.get(key) for key in ('after','lazy_detached','retain_directory','deferred_directory')} for row in cleanups])
