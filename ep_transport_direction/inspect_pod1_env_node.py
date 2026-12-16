"""Inspect replacement test environments; read only and import no NPU framework."""
import json
from pathlib import Path
import subprocess
import sys

suffix=int(sys.argv[1]);assert suffix in (55,56)
row=dict(host='7.248.102.'+str(suffix),read_only=True,npu_started=False)
p=subprocess.run(['docker','ps','-a','--format','{{json .}}'],capture_output=True,text=True,timeout=10)
assert p.returncode==0,'Container inventory query failed'
containers=[json.loads(s) for s in p.stdout.splitlines() if s.strip()][:24]
row['containers']=[{k:c.get(k) for k in ['Names','Image','State','Status']} for c in containers]
p=subprocess.run(['docker','images','--format','{{json .}}'],capture_output=True,text=True,timeout=10)
row['images']=[{k:c.get(k) for k in ['Repository','Tag','ID','Size']}
    for c in [json.loads(s) for s in p.stdout.splitlines() if s.strip()][:20]] if p.returncode==0 else []
probe='''import json,sys
from pathlib import Path
from importlib.metadata import version,PackageNotFoundError
packages={}
for n in ['torch','torch_npu','numpy']:
 try:packages[n]=version(n)
 except PackageNotFoundError:packages[n]=None
print(json.dumps(dict(python=sys.version.split()[0],executable=sys.executable,packages=packages,
 device_nodes=[i for i in range(8) if Path('/dev/davinci'+str(i)).exists()],
 sdk_latest=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()),
 sdk_env=Path('/usr/local/Ascend/ascend-toolkit/latest/set_env.sh').is_file())))
'''
candidates=[c for c in containers if c.get('State')=='running' and
    any(s in c.get('Names','').lower() for s in ['test','deepep','tilexr','develop'])][:4]
row['candidate_environments']=[]
for c in candidates:
    name=c['Names']
    info=subprocess.run(['docker','inspect','--format','{{json .HostConfig.NetworkMode}}',name],capture_output=True,text=True,timeout=8)
    item=dict(container=name,network_mode=json.loads(info.stdout) if info.returncode==0 else None)
    for python in ['/usr/local/python3.12.13/bin/python3','/usr/local/python3.12.16/bin/python3','python3']:
        p=subprocess.run(['docker','exec','-i',name,python,'-'],input=probe,capture_output=True,text=True,timeout=18)
        if p.returncode==0:
            item.update(json.loads(p.stdout));break
        item['last_probe_exit']=p.returncode
    row['candidate_environments'].append(item)
print(json.dumps(row))
