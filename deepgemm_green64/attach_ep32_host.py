"""将同一份32p源码和Host扩展只读挂载到四台同名容器。"""
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import time

CID='deepep-tilexr-pr3'
BASE='sha256:f8d97d2a40c1a3cc94c1f906d29e7ec26c81e7ee8d193508d1b64dcae1efe435'
work=Path(CONFIG['host_work'])
build=json.loads((work/'build-result.json').read_text())
assert build['candidate']==CONFIG['candidate'] and build['wheel_sha256']==CONFIG['wheel_sha256']
assert hashlib.sha256((work/'wheels'/Path(build['wheel']).name).read_bytes()).hexdigest()==CONFIG['wheel_sha256']
runtime=['/usr/bin/runc','--root','/run/pr3-portable-state']


def cli(args,timeout=30):
    p=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    if p.returncode:
        raise RuntimeError('container command failed: '+p.stderr[-900:])
    return p.stdout.strip()


def state():
    return json.loads(cli(runtime+['state',CID]))


current=state()
assert current['status']=='running'
bundle=Path(current['bundle'])
spec=json.loads((bundle/'config.json').read_text())
assert spec['annotations']['pr3.image']==BASE and spec['annotations']['pr3.host']==HOST
desired=dict(destination='/run/pr3-ep32-build',type='bind',source=str(work),options=['rbind','ro'])
found=[m for m in spec['mounts'] if m['destination']==desired['destination']]
if found!=[desired]:
    pids=json.loads(cli(runtime+['ps','--format','json',CID]))
    assert pids==[current['pid']],'task container has active workers'
    assert (Path('/proc')/str(current['pid'])/'cmdline').read_bytes().split(b'\0')[:2]==[b'/bin/sleep',b'infinity']
    (bundle/'config.before-ep32-test.json').write_text(json.dumps(spec,indent=2)+'\n')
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
    spec['mounts']=[m for m in spec['mounts'] if m['destination']!=desired['destination']]+[desired]
    spec['annotations']['pr3.test_candidate']=CONFIG['candidate']
    (bundle/'config.json').write_text(json.dumps(spec,indent=2)+'\n')
    with (bundle.parent/'ep32-test-start.log').open('wb') as log:
        started=subprocess.run(runtime+['run','--detach','--bundle',str(bundle),
                                        '--pid-file',str(bundle.parent/'init.pid'),CID],
                               stdin=subprocess.DEVNULL,stdout=log,stderr=log,timeout=90)
    assert started.returncode==0,'container startup failed; inspect ep32-test-start.log'
    assert state()['status']=='running'
check="""import deep_gemm,json,pathlib,torch
root=pathlib.Path('/run/pr3-ep32-build')
assert pathlib.Path(deep_gemm._C.__file__).is_relative_to(root/'venv')
build=json.loads((root/'build-result.json').read_text())
assert deep_gemm._C._tilexr_combine_protocol_version==2 and not torch.distributed.is_initialized()
assert all(pathlib.Path('/run/pr3-topology/'+name).is_file() for name in ('clos.json','topology.json'))
print(json.dumps(dict(candidate=build['candidate'],wheel_sha256=build['wheel_sha256'],extension=deep_gemm._C.__file__)))
"""
shell=('set -e; source /opt/pr3/runtime.env.sh; export TORCH_DEVICE_BACKEND_AUTOLOAD=0; '
       'export PYTHONPATH=/run/pr3-ep32-build/venv/lib/python3.12/site-packages:/usr/local/python3.12.16/lib/python3.12/site-packages; '+
       shlex.join(['/run/pr3-ep32-build/venv/bin/python3','-c',check]))
checked=json.loads(cli(runtime+['exec',CID,'/bin/bash','--noprofile','--norc','-c',shell],90).splitlines()[-1])
assert checked['candidate']==CONFIG['candidate'] and checked['wheel_sha256']==CONFIG['wheel_sha256']
print(json.dumps(dict(host=HOST,container=CID,status='ready',**checked,npu_workloads_started=False)),flush=True)
