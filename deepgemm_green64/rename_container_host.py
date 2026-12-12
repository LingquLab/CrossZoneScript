"""将本机已部署的任务容器统一改名，保存验证产物和原日志路径。"""
import json
from pathlib import Path
import subprocess
import time

OLD='pr3-2ff3f36-green-'+HOST.rsplit('.',1)[1]
NEW='deepep-tilexr-pr3'
IMAGE='sha256:f8d97d2a40c1a3cc94c1f906d29e7ec26c81e7ee8d193508d1b64dcae1efe435'
TAG='deepep-tilexr-pr3:VERIFIED-8P-16P-MTE-CLOS-URMA-20261212'
old_dir=Path('/run')/OLD
new_dir=Path('/run')/NEW
runtime=['/usr/bin/runc','--root','/run/pr3-portable-state']
journal=Path('/run')/('pr3-container-rename-'+HOST.rsplit('.',1)[1]+'.json')


def command(args,optional=False,timeout=30):
    result=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    if result.returncode:
        if optional:return None
        raise RuntimeError(args[0]+' '+args[1]+' failed: '+result.stderr[-900:])
    return result.stdout.strip()


def state(name):
    text=command(runtime+['state',name],optional=True)
    return json.loads(text) if text else None


def save(stage):
    pending=journal.with_suffix('.tmp')
    pending.write_text(json.dumps(dict(stage=stage,old=OLD,new=NEW,host=HOST,image_id=IMAGE))+'\n')
    pending.replace(journal)


def verify_sleep(pid,pids):
    assert pids==[pid],'container has active workers; preserve it'
    args=(Path('/proc')/str(pid)/'cmdline').read_bytes().split(b'\0')
    assert args[:2]==[b'/bin/sleep',b'infinity'],'container is not the owned idle sleep'


def rename_oci():
    existing=state(NEW)
    if existing is not None:
        assert existing['status']=='running'
        assert state(OLD) is None,'both old and new OCI containers exist; inspect before continuing'
        spec=json.loads((Path(existing['bundle'])/'config.json').read_text())
        assert spec['annotations']['pr3.image']==IMAGE and spec['annotations']['pr3.host']==HOST
        return
    previous=state(OLD)
    assert previous is not None and previous['status']=='running','old OCI container unavailable'
    assert Path(previous['bundle'])==old_dir/'bundle'
    spec=json.loads((old_dir/'bundle/config.json').read_text())
    assert spec['annotations']['pr3.image']==IMAGE and spec['annotations']['pr3.host']==HOST
    assert not old_dir.is_symlink() and old_dir.resolve().parent==Path('/run')
    assert not new_dir.exists() and not new_dir.is_symlink()
    pids=json.loads(command(runtime+['ps','--format','json',OLD]))
    verify_sleep(previous['pid'],pids)
    save('old_verified')
    for sig in ('TERM','KILL'):
        verify_sleep(previous['pid'],json.loads(command(runtime+['ps','--format','json',OLD])))
        command(runtime+['kill',OLD,sig])
        for _ in range(30):
            stopped=state(OLD)
            if stopped is not None and stopped['status']=='stopped':
                break
            time.sleep(.1)
        else:
            continue
        break
    assert state(OLD)['status']=='stopped','owned container stop incomplete'
    save('old_stopped')
    command(runtime+['delete',OLD])
    save('old_deleted')
    old_dir.rename(new_dir)
    save('directory_moved')
    original=new_dir/'bundle/config.before-unified-name.json'
    original.write_text(json.dumps(spec,indent=2)+'\n')
    for mount in spec['mounts']:
        source=mount.get('source','')
        if source.startswith(str(old_dir)+'/'):
            mount['source']=str(new_dir)+source[len(str(old_dir)):]
    spec['linux']['cgroupsPath']='/pr3-portable/'+NEW
    spec['annotations'].update({'pr3.deployment':NEW,'pr3.image_tag':TAG})
    (new_dir/'bundle/config.json').write_text(json.dumps(spec,indent=2)+'\n')
    old_dir.symlink_to(new_dir,target_is_directory=True)
    save('config_ready')
    with (new_dir/'rename-start.log').open('wb') as log:
        p=subprocess.run(runtime+['run','--detach','--bundle',str(new_dir/'bundle'),
                                 '--pid-file',str(new_dir/'init.pid'),NEW],
                         stdin=subprocess.DEVNULL,stdout=log,stderr=log,timeout=60)
    if p.returncode:
        raise RuntimeError('renamed OCI startup failed: '+(new_dir/'rename-start.log').read_text(errors='replace')[-900:])
    assert state(NEW)['status']=='running'
    assert state(OLD) is None
    save('new_running')


def rename_docker():
    inspect=lambda name:command(['docker','container','inspect',name],optional=True)
    existing=inspect(NEW)
    if existing:
        info=json.loads(existing)[0]
        assert info['Image']==IMAGE and info['State']['Running']
    else:
        previous=json.loads(inspect(OLD) or '[]')
        assert len(previous)==1
        info=previous[0]
        assert info['Image']==IMAGE and info['State']['Running']
        assert info['Config']['Labels'].get('pr3.deployment')==OLD
        processes=command(['docker','top',OLD,'-eo','pid']).splitlines()[1:]
        verify_sleep(info['State']['Pid'],[int(p.strip()) for p in processes])
        save('old_verified')
        command(['docker','rename',OLD,NEW])
        if not new_dir.exists():
            new_dir.symlink_to(old_dir,target_is_directory=True)
    current=command(['docker','image','inspect','--format','{{.Id}}',TAG],optional=True)
    if current is None:
        command(['docker','tag',IMAGE,TAG])
    else:
        assert current==IMAGE
    old_tag='deepep-pr3:green64-2ff3f36-cann921-20261212'
    if command(['docker','image','inspect','--format','{{.Id}}',old_tag],optional=True)==IMAGE:
        command(['docker','image','rm',old_tag])
    assert inspect(OLD) is None
    save('new_running')


old_state=state(OLD)
new_state=state(NEW)
if old_state is not None or new_state is not None:
    rename_oci()
    executor=runtime+['exec',NEW]
    kind='runc'
else:
    rename_docker()
    executor=['docker','exec',NEW]
    kind='docker'
probe="""import hashlib,importlib.metadata as m,json,pathlib
root=pathlib.Path('/opt/pr3')
doc=json.loads((root/'build.json').read_text())
assert doc['candidate']=='2ff3f36a450a721cce0439cbf674c31a67ec8a6d'
assert all(m.version(k)==v for k,v in doc['parser_versions'].items())
assert hashlib.sha256(next((root/'wheels').glob('deep_gemm-*.whl')).read_bytes()).hexdigest()==doc['wheel_sha256']
assert hashlib.sha256((root/'TileXR/install/lib64/libtile-comm.so').read_bytes()).hexdigest()==doc['sdk_library_sha256']
print('verified')
"""
assert command(executor+['/opt/pr3/venv/bin/python3','-c',probe],timeout=90)=='verified'
save('verified')
result=dict(host=HOST,container=NEW,previous_name=OLD,image_tag=TAG,image_id=IMAGE,
            runtime=kind,status='running',artifacts_verified=True,npu_workloads_started=False)
(new_dir/'deployment.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result),flush=True)
