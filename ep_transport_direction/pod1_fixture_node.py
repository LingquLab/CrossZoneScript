"""Create a labelled, bounded test fixture from the retained local test image."""
import json
from pathlib import Path
import stat
import subprocess
import sys

suffix=int(sys.argv[1]);assert suffix in (55,56)
name='megamoepod-4abdd6b8-transport-v1'
image='deepep_test_zzy:a-ep64-20261213'
expected_image={55:'75647a6d2df8',56:'696f9817db28'}[suffix]
session='4abdd6b8-28d3-419a-b8e3-f58c6e66f687'
receipt=Path('/dev/shm/megamoepod-4abdd6b8-transport-fixture-v2.json')
assert not receipt.exists(),'Read the existing fixture receipt before replay'
record=dict(host='7.248.102.'+str(suffix),container=name,image=image,npu_started=False,phase='INSPECTING')

def run(argv,timeout=20):
    p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout)
    assert p.returncode==0, ' '.join(argv[:2])+' failed: '+p.stderr[-450:]
    return p.stdout

try:
    image_info=json.loads(run(['docker','image','inspect',image]))[0]
    assert image_info['Id'].split(':')[-1].startswith(expected_image), 'Test image changed'
    assert image_info['Architecture']=='arm64'
    record['image_id']=image_info['Id']
    existing=subprocess.run(['docker','container','inspect',name],capture_output=True,text=True,timeout=10)
    assert existing.returncode!=0,'Named fixture already exists; inspect it before reuse'
    required=['/dev/davinci'+str(i) for i in range(8)]+['/dev/davinci_manager','/dev/hisi_hdc']
    assert all(Path(p).exists() and stat.S_ISCHR(Path(p).stat().st_mode) for p in required), 'Required NPU device nodes are missing'
    # Atlas 950 on these hosts uses UMMU; devmm_svm is absent.
    assert Path('/dev/ummu').exists() and Path('/dev/uburma').is_dir(), 'UMMU/UBURMA device layout changed'
    devices=set(required)
    for base in ['/dev/ummu','/dev/uburma','/dev/urma','/dev/devmm_svm']:
        p=Path(base)
        candidates=list(p.iterdir()) if p.is_dir() else [p]
        for item in candidates:
            if item.exists() and stat.S_ISCHR(item.stat().st_mode):devices.add(str(item))
    mounts=[]
    for path in ['/usr/local/Ascend/driver','/usr/local/Ascend/add-ons',
                 '/etc/ascend_install.info','/etc/hccn.conf','/etc/hccl_rootinfo.json']:
        p=Path(path)
        if p.exists():mounts.append((str(p.resolve()),path))
    assert any(dst=='/usr/local/Ascend/driver' for src,dst in mounts)
    argv=['docker','create','--name',name,'--label','megamoepod.session='+session,
          '--label','megamoepod.purpose=transport-direction','--network','host','--shm-size','1g',
          '--ulimit','memlock=-1:-1','--security-opt','no-new-privileges']
    for device in sorted(devices):argv+=['--device',device+':'+device+':rwm']
    for src,dst in mounts:argv+=['--mount','type=bind,src='+src+',dst='+dst+',readonly']
    # Override the image entrypoint: the fixture itself starts no model or NPU job.
    argv+=['--entrypoint','/bin/bash',image,'-c','exec sleep 7200']
    record.update(phase='CREATING',devices=sorted(devices),readonly_mounts=[dst for _,dst in mounts],lifetime_seconds=7200)
    receipt.write_text(json.dumps(record,indent=2))
    record['container_id']=run(argv,45).strip()
    record['phase']='STARTING';receipt.write_text(json.dumps(record,indent=2))
    run(['docker','start',name],30)
    bootstrap='''set -eu
mkdir -p /opt/megamoepod
for probe_python in /usr/local/python3.12.16/bin/python3 /usr/local/python3.12.13/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
 if [ -x "$probe_python" ] && "$probe_python" -c 'import sys;sys.exit(0 if sys.version_info[:2]==(3,12) else 1)' 2>/dev/null; then
  ln -s "$probe_python" /opt/megamoepod/python3
  exec /opt/megamoepod/python3 -c 'import json,sys;print(json.dumps(dict(python=sys.version.split()[0],executable=sys.executable)))'
 fi
done
exit 32
'''
    record.update(json.loads(run(['docker','exec',name,'/bin/bash','-c',bootstrap],20)))
    record['python_alias']='/opt/megamoepod/python3'
    record['phase']='CPU_FIXTURE_READY'
except Exception as exc:
    record.update(phase='FIXTURE_FAILED',error=str(exc)[:700])
receipt.write_text(json.dumps(record,indent=2))
print(json.dumps(record))
if record['phase']!='CPU_FIXTURE_READY':raise SystemExit(1)
