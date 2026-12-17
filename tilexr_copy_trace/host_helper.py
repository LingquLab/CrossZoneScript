"""读取设备占用，或仅启动、读取和清理本次运行拥有的进程。"""
from concurrent.futures import ThreadPoolExecutor
import base64
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time

config=__CONFIG__
assert config.get('execution_authorized') is True, 'Prepared plans cannot launch or manage a run'
index=int(sys.argv[1]);action=sys.argv[2]
node=config['nodes'][index]
root=config['root'];run_id=config['run_id']
control=Path('/dev/shm')/('tilexr-native-control-'+config['name'])

def owner(pid):
    try:
        env=dict(p.split(b'=',1) for p in Path('/proc',str(pid),'environ').read_bytes().split(b'\0') if b'=' in p)
        return env.get(b'TILEXR_TEST_RUN_ID')==run_id.encode() and env.get(b'MEGAMOE_TEST_ROOT')==root.encode()
    except (OSError,ValueError):return False

def tick(pid):
    try:return Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()[19]
    except (OSError,IndexError):return None

def owned():
    return {int(p.name):tick(int(p.name)) for p in Path('/proc').iterdir() if p.name.isdigit() and owner(int(p.name))}

def snapshot(device):
    try:
        p=subprocess.run([shutil.which('npu-smi') or '/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(device)],
                         capture_output=True,text=True,timeout=10)
        pids=sorted(set(map(int,re.findall(r'Process id\s*:\s*(\d+)',p.stdout))))
        known=p.returncode==0 and bool(re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)',p.stdout))
        return dict(device=device,state=('busy' if pids else 'idle') if known else 'unknown',pids=pids,
                    foreign=[pid for pid in pids if not owner(pid)])
    except (OSError,subprocess.TimeoutExpired):return dict(device=device,state='unknown',pids=[],foreign=[])

def container(code,timeout=25):
    p=subprocess.run(['docker','exec','-i',node['container'],node['python'],'-'],
                     input=code,capture_output=True,text=True,timeout=timeout)
    if p.returncode:return dict(status='STATE_READ_FAILED',exit=p.returncode,error=p.stderr[-250:])
    return json.loads(p.stdout)

if action=='snapshot':
    with ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(snapshot,range(8)))
    result=dict(devices=devices,idle=all(d['state']=='idle' for d in devices),known=all(d['state']!='unknown' for d in devices),
                foreign=sorted({pid for d in devices for pid in d['foreign']}))
elif action=='ready':
    code='''import hashlib,json
from pathlib import Path
root=Path(ROOT)
expected=HASHES
assert json.loads((root/'prepare.json').read_text())['revision']==REVISION
for relative,digest in expected.items():assert hashlib.sha256((root/'install'/relative).read_bytes()).hexdigest()==digest
assert not (root/NAME).exists(),'Refusing to replay an existing run'
print(json.dumps(dict(ready=True)))
'''.replace('ROOT',repr(root)).replace('HASHES',repr(config['sha256'])).replace('REVISION',repr(config['revision'])).replace('NAME',repr(config['name']))
    result=container(code)
    assert result.get('ready') is True,'Native deployment is not ready'
elif action=='ports':
    result={}
    if index==0:
        for port in [config['control_port'],config['comm_port']+config['domain']]:
            sock=socket.socket()
            try:sock.bind(('0.0.0.0',port));result[str(port)]='free'
            except OSError:result[str(port)]='busy'
            finally:sock.close()
elif action=='start':
    control.mkdir(exist_ok=True)
    receipt=control/'launch.json'
    with receipt.open('x') as f:f.write(json.dumps(dict(status='RESERVED',run_id=run_id)))
    wrapper='import base64;exec(base64.b64decode('+repr(config['supervisor64'])+'))'
    command=['docker','exec','-e','TILEXR_NODE_INDEX='+str(index),'-e','TILEXR_TEST_RUN_ID='+run_id,
             '-e','MEGAMOE_TEST_ROOT='+root,node['container'],node['python'],'-c',wrapper]
    env=dict(os.environ,TILEXR_TEST_RUN_ID=run_id,MEGAMOE_TEST_ROOT=root)
    with (control/'supervisor.log').open('x') as log:
        p=subprocess.Popen(command,env=env,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)
    result=dict(status='STARTED',pid=p.pid,start_tick=tick(p.pid),run_id=run_id)
    receipt.write_text(json.dumps(result))
elif action in ('status','harvest'):
    code='''import json
from pathlib import Path
root=Path(ROOT)/NAME
p=root/'state.json'
r=json.loads(p.read_text()) if p.exists() else dict(status='NOT_STARTED')
r['closed']=[];r['ready']=[];r['cases']=[];r['errors']=[];r['sample_counts']={};r['samples']=[];r['addresses']=[];r['copy_trace_iterations']=[];r['copy_trace_summaries']=[]
for log in sorted(root.glob('rank*.log')):
 lines=log.read_text(errors='replace').splitlines()
 for line in lines:
  try:value=json.loads(line)
  except ValueError:continue
  if not isinstance(value,dict):continue
  if value.get('stage')=='closed':r['closed'].append(value)
  if value.get('stage')=='ready':r['ready'].append(value)
  if value.get('stage')=='copy_trace_iteration':r['copy_trace_iterations'].append(value)
  if value.get('stage')=='copy_trace_summary':r['copy_trace_summaries'].append(value)
  if value.get('stage')=='case':r['cases'].append(value)
  if value.get('stage') in ['address_row','receiver_address_row']:r['addresses'].append(value)
  if value.get('stage')=='sample' and value.get('sample',-1)>=0:
   key=str(value['peer'])+':'+str(value['buffers']);r['sample_counts'][key]=r['sample_counts'].get(key,0)+1
   r['samples'].append(value)
 r['errors'] += [dict(rank=log.stem,line=s[:350]) for s in lines if any(w in s for w in ['peer send failed','mismatch_offset','error code','Error','failed:'])][-4:]
print(json.dumps(r))
'''.replace('ROOT',repr(root)).replace('NAME',repr(config['name']))
    result=container(code)
    if action=='status':
        result.pop('samples',None);result.pop('copy_trace_iterations',None)
    receipt=control/'launch.json'
    if receipt.exists():
        launch=json.loads(receipt.read_text());now=tick(launch.get('pid',-1))
        result['supervisor_alive']=now is not None and now==launch.get('start_tick')
    if action=='harvest':
        result['log_sha256']=container('''import hashlib,json
from pathlib import Path
p=Path(ROOT)/NAME
print(json.dumps({q.name:hashlib.sha256(q.read_bytes()).hexdigest() for q in p.glob('rank*.log')}))
'''.replace('ROOT',repr(root)).replace('NAME',repr(config['name'])))
elif action=='cleanup':
    captured=owned()
    for pid,start in captured.items():
        if start is not None and owner(pid) and tick(pid)==start:
            try:os.kill(pid,signal.SIGTERM)
            except ProcessLookupError:pass
    if captured:time.sleep(3)
    for pid,start in captured.items():
        if start is not None and owner(pid) and tick(pid)==start:
            try:os.kill(pid,signal.SIGKILL)
            except ProcessLookupError:pass
    remaining=owned()
    result=dict(captured=len(captured),owned_remaining=len(remaining),remaining_pids=sorted(remaining))
else:raise ValueError('Unknown native helper action')
print(json.dumps(result))
