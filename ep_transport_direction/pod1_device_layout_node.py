"""Read device-node layout and a stopped test container's device configuration."""
import json
from pathlib import Path
import stat
import subprocess
import sys

suffix=int(sys.argv[1]);assert suffix in (55,56)
row=dict(host='7.248.102.'+str(suffix),read_only=True,npu_started=False)
required=['/dev/davinci'+str(i) for i in range(8)]+['/dev/davinci_manager','/dev/devmm_svm','/dev/hisi_hdc']
paths=set(required)
for pattern in ['davinci*','devmm*','hisi_hdc*','uburma*','urma*']:
 for p in Path('/dev').glob(pattern):
  paths.add(str(p))
  if p.is_dir():paths.update(str(q) for q in p.iterdir())
row['devices']=[]
for name in sorted(paths):
 p=Path(name)
 r=dict(path=name,exists=p.exists())
 if p.exists():r.update(character=stat.S_ISCHR(p.stat().st_mode),directory=p.is_dir())
 row['devices'].append(r)
row['missing_required']=[x for x in required if not Path(x).exists() or not stat.S_ISCHR(Path(x).stat().st_mode)]
name='ep16_r2_e03-e03b-a1_'+('p0' if suffix==55 else 'd0')
p=subprocess.run(['docker','inspect',name],capture_output=True,text=True,timeout=12)
if p.returncode==0:
 config=json.loads(p.stdout)[0]
 host=config['HostConfig']
 row['reference']=dict(name=name,privileged=host.get('Privileged'),devices=host.get('Devices'),
  device_cgroup_rules=host.get('DeviceCgroupRules'),network_mode=host.get('NetworkMode'),
  driver_mounts=[{k:m.get(k) for k in ['Source','Destination','RW']} for m in config.get('Mounts',[])
   if m.get('Destination','').startswith(('/usr/local/Ascend/driver','/usr/local/Ascend/add-ons','/etc/hccl','/etc/hccn','/dev/'))])
p=subprocess.run(['docker','inspect','--format','{{.State.Status}}','megamoepod-4abdd6b8-transport-v1'],capture_output=True,text=True,timeout=8)
row['owned_fixture_exists']=p.returncode==0
if p.returncode==0:row['owned_fixture_status']=p.stdout.strip()
print(json.dumps(row))
