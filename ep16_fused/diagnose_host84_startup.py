import json,pathlib,subprocess
from transport import find_ssh
REMOTE=r'''
import json,pathlib,subprocess
base=pathlib.Path('/root/deepep-build-validation');root=base/'ep16-fused-rdma-a2c66dc-host84-v1/ll-st-bs32-m256-clock-v1'
r={'host':'90.90.93.84','device_launch':False}
r['previous_stdout']=(root/'test.stdout.log').read_text(errors='replace')[:1800]
r['previous_stderr_start']=(root/'test.stderr.log').read_text(errors='replace')[:1600]
r['command']=json.loads((root/'test-command.json').read_text())
paths=[]
for parent in [base/'ep16-p2p3-native-host84-bs256-v1/p2-build-clean-v1',base/'ep16-p2p3-native-host84-bs256-v1/p2-case']:
 for name in ['config.json','prepare-receipt.json','test-command.json','run.sh','environment.sh']:
  p=parent/name
  if p.is_file():
   if p.suffix=='.json':
    d=json.loads(p.read_text());paths.append({'file':str(p),'fields':{k:v for k,v in d.items() if k in ['python','runtimes','cann','sdk','argv','exports','status','environment']}})
   else:paths.append({'file':str(p),'launch_lines':[s[:350] for s in p.read_text().splitlines() if any(x in s for x in ['python','torchrun','MASTER','RANK','PYTHONPATH','source '])][:14]})
r['prior_configuration']=paths
py=root/'runtime/bin/python'
probe="""
import os,json,importlib.util,socket
os.environ['TORCH_DEVICE_BACKEND_AUTOLOAD']='0'
import torch
from datetime import timedelta
from torch.distributed import TCPStore
s=socket.socket();s.bind(('127.0.0.1',0));port=s.getsockname()[1];s.close()
a=TCPStore('127.0.0.1',port,15,True,timedelta(seconds=10),wait_for_workers=False,use_libuv=False)
b=TCPStore('127.0.0.1',port,None,False,timedelta(seconds=10),use_libuv=False)
a.set('probe','ready');assert b.get('probe')==b'ready'
print(json.dumps({'tcpstore_server_client':'PASS','torch':torch.__version__,'pytest':importlib.util.find_spec('pytest').origin}))
"""
p=subprocess.run([str(py),'-c',probe],capture_output=True,text=True,timeout=40)
(root/'tcpstore-cpu-probe.stdout.log').write_text(p.stdout);(root/'tcpstore-cpu-probe.stderr.log').write_text(p.stderr)
r['cpu_probe']={'exit_code':p.returncode,'stdout':p.stdout[-1200:],'stderr':p.stderr[-1400:]}
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.84'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=100)
pathlib.Path('diag84.stdout.log').write_text(p.stdout,encoding='utf-8');pathlib.Path('diag84.stderr.log').write_text(p.stderr,encoding='utf-8')
if p.returncode:raise RuntimeError('Host84 diagnosis failed: '+p.stderr[-1500:])
d=json.loads(p.stdout);s=json.dumps(d,separators=(',',':'));assert len(s.encode())<22000;print(s)
