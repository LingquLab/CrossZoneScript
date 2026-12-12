"""从共享归档启动当前节点的专用容器，并核对容器内的编译产物。"""
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

archive=Path(REPORT['archive'])
image=REPORT['image_id']
tag=REPORT['tag']
node='pr3-2ff3f36-green-'+HOST.rsplit('.',1)[1]
local=Path('/run')/node
local.mkdir(exist_ok=True)
lock=(local/'deploy.lock').open('a+')
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)

def docker(*args, timeout=60, optional=False):
    p=subprocess.run(['docker',*args],capture_output=True,timeout=timeout)
    if p.returncode:
        if optional:return None
        raise RuntimeError('docker '+args[0]+' '+p.stderr.decode(errors='replace')[-400:])
    return p.stdout.decode().strip()

assert archive.is_file() and archive.stat().st_size==REPORT['archive_bytes']
prior=docker('image','inspect','--format','{{.Id}}',tag,optional=True)
if prior is not None and prior!=image:
    raise RuntimeError('existing tag points to another image')
if prior!=image:
    data=Path(docker('info','--format','{{.DockerRootDir}}'))
    free=shutil.disk_usage(data).free
    # 系统Docker会在data-root展开归档再恢复各层，空间不足时转共享rootfs部署。
    if free < REPORT['image_size']+REPORT['archive_bytes']+4*1024**3:
        print(json.dumps(dict(host=HOST,status='needs_shared_rootfs',docker_free=free)))
        raise SystemExit(0)
    docker('load','-i',str(archive),timeout=1800)
assert docker('image','inspect','--format','{{.Id}}',tag)==image
existing=docker('container','inspect','--format','{{.Image}} {{index .Config.Labels "pr3.deployment"}} {{.State.Status}}',node,optional=True)
if existing is not None:
    assert existing==image+' '+node+' running','existing container requires inspection'
else:
    devices=[Path('/dev/davinci'+str(i)) for i in range(8)]+[Path('/dev/davinci_manager'),Path('/dev/ummu/tid')]
    ub=sorted(p for p in Path('/dev/uburma').glob('*') if p.is_char_device())
    assert ub and all(p.is_char_device() for p in devices)
    devices+=ub+[Path(p) for p in ('/dev/hisi_hdc','/dev/devmm_svm') if Path(p).is_char_device()]
    topology=local/'topology';topology.mkdir(exist_ok=True)
    output=local/'out';output.mkdir(exist_ok=True)
    argv=['run','-d','--label','pr3.deployment='+node,'--name',node,'--network','host','--shm-size','16g',
          '--ulimit','nofile=65536:65536','--tmpfs','/tmp:rw,nosuid,nodev,size=8g',
          '--env','TILEXR_UDMA_ROOTINFO_PATH=/run/pr3-topology/clos.json',
          '--env','DG_JIT_CACHE_DIR=/run/pr3-out/jit','--volume',str(output)+':/run/pr3-out:rw',
          '--volume',str(topology)+':/run/pr3-topology:ro']
    for p in devices:argv+=['--device',str(p)]
    for p in ('/usr/local/Ascend/driver','/etc/ascend_install.info','/etc/hccn.conf'):
        assert Path(p).exists(),p
        argv+=['--volume',p+':'+p+':ro']
    docker(*argv,'--entrypoint','/bin/sleep',image,'infinity',timeout=120)
probe="""import hashlib,importlib.metadata as m,json,pathlib
from pathlib import Path
root=Path('/opt/pr3')
b=json.loads((root/'build.json').read_text())
assert all(m.version(k)==v for k,v in b['parser_versions'].items())
assert hashlib.sha256((root/'TileXR/install/lib64/libtile-comm.so').read_bytes()).hexdigest()==b['sdk_library_sha256']
assert hashlib.sha256(next((root/'wheels').glob('deep_gemm-*.whl')).read_bytes()).hexdigest()==b['wheel_sha256']
assert all(Path('/dev/davinci'+str(i)).is_char_device() for i in range(8))
assert Path('/dev/ummu/tid').is_char_device() and any(p.is_char_device() for p in Path('/dev/uburma').glob('*'))
assert not any(p.is_char_device() for p in Path('/dev/infiniband').glob('*'))
print(json.dumps(b))
"""
evidence=json.loads(docker('exec',node,'/opt/pr3/venv/bin/python3','-c',probe))
print(json.dumps(dict(host=HOST,container=node,image=image,status='running',artifacts=evidence,npu_workloads_started=False)))
