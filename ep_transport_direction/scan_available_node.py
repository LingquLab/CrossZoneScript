"""Read host NPU occupancy and approved test-container metadata only."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

suffix=int(sys.argv[1]);assert suffix in range(53,69)
row=dict(host='7.248.102.'+str(suffix),read_only=True,npu_started=False)
binary=shutil.which('npu-smi') or '/usr/local/sbin/npu-smi'
try:
 p=subprocess.run([binary,'info'],capture_output=True,text=True,timeout=10)
 row['health']=[dict(device=int(i),model=m,health=h) for i,m,h in
  re.findall(r'^\|\s*(\d+)\s*\|\s*(Ascend\w+)\s*\|\s*(\w+)\s*\|',p.stdout,re.M)]
except (OSError,subprocess.TimeoutExpired):row['health']=[]
def read_device(device):
 try:
  p=subprocess.run([binary,'info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=10)
  pids=set(map(int,re.findall(r'Process id\s*:\s*(\d+)',p.stdout)))
  known=p.returncode==0 and bool(re.search(r'NPU ID\s*:\s*'+str(device)+r'(?:\s|$)',p.stdout))
  return dict(device=device,state=('busy' if pids else 'idle') if known else 'unknown',
   process_count=len(pids),live_process_count=sum(Path('/proc',str(pid)).exists() for pid in pids))
 except (OSError,subprocess.TimeoutExpired):return dict(device=device,state='unknown')
with ThreadPoolExecutor(max_workers=8) as pool:row['devices']=list(pool.map(read_device,range(8)))
row['occupancy']='idle' if all(d['state']=='idle' for d in row['devices']) else (
 'unknown' if any(d['state']=='unknown' for d in row['devices']) else 'busy')
p=subprocess.run(['docker','ps','--format','{{json .}}'],capture_output=True,text=True,timeout=10)
items=[json.loads(s) for s in p.stdout.splitlines() if s.strip()] if p.returncode==0 else []
row['running_container_count']=len(items)
row['test_containers']=[dict(container=c['Names'],image=c['Image']) for c in items
 if c['Names'] in ['deepep_test','deepep_test_zzy','megamoepod-4abdd6b8-transport-v1']]
probe='''import json,sys
from pathlib import Path
from importlib.metadata import version,PackageNotFoundError
packages={}
for n in ['torch','torch_npu','numpy']:
 try:packages[n]=version(n)
 except PackageNotFoundError:packages[n]=None
print(json.dumps(dict(python=sys.version.split()[0],executable=sys.executable,packages=packages,
 sdk=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()),
 sdk_env=Path('/usr/local/Ascend/ascend-toolkit/latest/set_env.sh').is_file(),
 device_nodes=[i for i in range(8) if Path('/dev/davinci'+str(i)).exists()])))
'''
for c in row['test_containers']:
 c['probe_exit']=None
 for python in ['/usr/local/python3.12.13/bin/python3','/usr/local/python3.12.16/bin/python3','python3']:
  p=subprocess.run(['docker','exec','-i',c['container'],python,'-'],input=probe,capture_output=True,text=True,timeout=15)
  c['probe_exit']=p.returncode
  if p.returncode==0:
   c.update(json.loads(p.stdout));break
p=subprocess.run(['docker','images','--format','{{.Repository}}:{{.Tag}}'],capture_output=True,text=True,timeout=10)
row['test_image_present']=p.returncode==0 and 'deepep_test_zzy:a-ep64-20261213' in p.stdout.splitlines()
print(json.dumps(row))
