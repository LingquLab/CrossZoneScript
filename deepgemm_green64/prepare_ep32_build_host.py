"""给65的等待容器挂载独立共享构建目录，CPU编译32p扩展。"""
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import time

CID='deepep-tilexr-pr3'
BASE_IMAGE='sha256:f8d97d2a40c1a3cc94c1f906d29e7ec26c81e7ee8d193508d1b64dcae1efe435'
root=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212')
work=Path(CONFIG['host_work'])
assert work.parent==root/'work' and work.name=='ep32-'+CONFIG['candidate'][:12]
assert (work/'source.tar').stat().st_size==CONFIG['bytes']
assert hashlib.sha256((work/'source.tar').read_bytes()).hexdigest()==CONFIG['archive_sha256']
lock=(work/'prepare.lock').open('a+')
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
runtime=['/usr/bin/runc','--root','/run/pr3-portable-state']


def cli(args,timeout=30):
    p=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    if p.returncode:
        raise RuntimeError('command failed: '+p.stderr[-1000:])
    return p.stdout.strip()


def state():
    return json.loads(cli(runtime+['state',CID]))


current=state()
assert current['status']=='running'
bundle=Path(current['bundle'])
spec=json.loads((bundle/'config.json').read_text())
assert spec['annotations']['pr3.image']==BASE_IMAGE and spec['annotations']['pr3.host']=='7.248.102.65'
mount=dict(destination='/run/pr3-ep32-build',type='bind',source=str(work),options=['rbind','rw'])
previous=[p for p in spec['mounts'] if p['destination']==mount['destination']]
if previous!=[mount]:
    if previous:
        assert len(previous)==1
        prior=Path(previous[0]['source'])
        assert prior.parent==root/'work' and prior.name.startswith('ep32-'),'unexpected build directory already mounted'
    pids=json.loads(cli(runtime+['ps','--format','json',CID]))
    assert pids==[current['pid']],'task container has active workers'
    assert (Path('/proc')/str(current['pid'])/'cmdline').read_bytes().split(b'\0')[:2]==[b'/bin/sleep',b'infinity']
    (bundle/('config.before-ep32-build-'+CONFIG['candidate'][:12]+'.json')).write_text(json.dumps(spec,indent=2)+'\n')
    for sig in ('TERM','KILL'):
        assert json.loads(cli(runtime+['ps','--format','json',CID]))==pids
        cli(runtime+['kill',CID,sig])
        for _ in range(30):
            if state()['status']=='stopped':
                break
            time.sleep(.1)
        else:
            continue
        break
    assert state()['status']=='stopped'
    cli(runtime+['delete',CID])
    spec['mounts']=[m for m in spec['mounts'] if m['destination']!=mount['destination']]+[mount]
    spec['annotations']['pr3.build_candidate']=CONFIG['candidate']
    (bundle/'config.json').write_text(json.dumps(spec,indent=2)+'\n')
    with (bundle.parent/'ep32-build-start.log').open('wb') as log:
        started=subprocess.run(runtime+['run','--detach','--bundle',str(bundle),
                                        '--pid-file',str(bundle.parent/'init.pid'),CID],
                               stdin=subprocess.DEVNULL,stdout=log,stderr=log,timeout=90)
    assert started.returncode==0,'container startup failed; inspect ep32-build-start.log'
    assert state()['status']=='running'
logs=work/'logs'
logs.mkdir(exist_ok=True)
payload='CONFIG='+repr(CONFIG)+'\n'+CPU_BUILD
command='set -e; source /opt/pr3/runtime.env.sh; export TORCH_DEVICE_BACKEND_AUTOLOAD=0; cd /opt/pr3; exec /opt/pr3/venv/bin/python3 -'
with (logs/'build-outer.log').open('wb') as log:
    p=subprocess.run(runtime+['exec',CID,'/usr/bin/timeout','-k','20s','2700s',
                             '/bin/bash','--noprofile','--norc','-c',command],
                     input=payload.encode(),stdout=log,stderr=log,timeout=2750)
if p.returncode:
    raise RuntimeError('CPU build failed; '+str(logs/'build-outer.log')+'; '+
                       (logs/'build-outer.log').read_text(errors='replace')[-1600:])
report=json.loads((work/'build-result.json').read_text())
report['host_work']=str(work)
report['wheel_host']=str(work/Path(report['wheel']).relative_to('/run/pr3-ep32-build'))
report.update(host='7.248.102.65',container=CID)
print(json.dumps(report),flush=True)
