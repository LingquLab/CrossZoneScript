"""Inspect native execution prerequisites and retained HCCL records without loading NPU runtime."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

suffix=int(sys.argv[1])
container=sys.argv[2] if len(sys.argv)>2 else 'deepep_test'
assert container in {'deepep_test','deepep_test_zzy','megamoepod-4abdd6b8-transport-v1'}
row=dict(host='7.248.102.'+str(suffix),container=container,read_only=True,npu_started=False)
row['container_running']=subprocess.run(['docker','inspect','--format','{{.State.Running}}',container],capture_output=True,text=True,timeout=8).stdout.strip()=='true'
probe='''import hashlib,json,os,shutil,subprocess
from pathlib import Path
row=dict(sdk=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()),
 tools={name:shutil.which(name) for name in ['mpirun','mpicc','cmake','g++','bash','readelf']})
roots=[Path('/usr/local/Ascend/ascend-toolkit/latest/tools/hccl_test'),
 Path('/usr/local/Ascend/cann-9.3.0.P257/tools/hccl_test'),Path('/usr/local/Ascend/cann-9.2.0/tools/hccl_test')]
row['hccl_test']=[]
for root in roots:
 if not root.is_dir():continue
 files=[]
 for pattern in ['README*','Makefile','CMakeLists.txt','src/main*','src/*test*','include/*']:
  files.extend(root.glob(pattern))
 entry=dict(root=str(root),binary_exists=(root/'bin/all_reduce_test').is_file(),files=[str(p.relative_to(root)) for p in files[:20] if p.is_file()])
 readmes=[p for p in files if p.is_file() and p.name.lower().startswith('readme')]
 entry['invocation_lines']=[]
 for p in readmes[:2]:
  text=p.read_text(errors='replace')[:200000]
  entry['invocation_lines'] += [s[:250] for s in text.splitlines() if any(w in s for w in ['mpirun','aiv_only','rank_table','-a ','all_reduce_test'])][:12]
 binary=root/'bin/all_reduce_test'
 if binary.is_file():entry['sha256']=hashlib.sha256(binary.read_bytes()).hexdigest()
 row['hccl_test'].append(entry)
for path in ['/usr/local/Ascend/driver/version.info','/usr/local/Ascend/driver/ascend_install.info']:
 p=Path(path)
 if p.is_file():
  row.setdefault('versions',{})[path]=[s[:140] for s in p.read_text(errors='replace').splitlines()
    if s.strip().startswith(('Version=','version=','Version:','Driver_','Firmware_'))][:8]
row['root_info_present']=Path('/etc/hccl_rootinfo.json').is_file()
print(json.dumps(row))
'''
p=subprocess.run(['docker','exec','-i',container,'python3','-'],
                 input=probe,capture_output=True,text=True,timeout=35)
row['query_exit']=p.returncode
if p.returncode==0:row['environment']=json.loads(p.stdout)
print(json.dumps(row))
