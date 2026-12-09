"""Compile the pinned deferred-CQ change on .84 using retained dependencies; start no NPU workload."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
n=Path(cfg['namespace']);assert re.fullmatch(r'ep32-source-plan-[a-z0-9-]+',str(n))
revision=cfg['revision'];assert re.fullmatch(r'[0-9a-f]{40}',revision)
s=json.loads((n/'prepare-state.json').read_text());host='90.90.93.84';dependency=s['hosts'][host]['root']
receipt=n/('cq-tail-build-'+revision[:7]+'.json');assert not receipt.exists(),'Inspect existing build before repeating'
w=Path(tempfile.mkdtemp(prefix='cq-tail-'+revision[:7]+'-',dir=n)).resolve()
r=dict(revision=revision,host=host,dependency_root=dependency,green_work=str(w),status='RUNNING',stage='fetch',npu_workload_started=False)
def save():receipt.write_text(json.dumps(r,indent=2),encoding='utf-8')
def command(name,args,timeout=150,input=None):
 p=subprocess.run(args,capture_output=True,input=input,timeout=timeout)
 (w/(name+'.stdout')).write_bytes(p.stdout);(w/(name+'.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,name+' failed; inspect retained diagnostics'
 return p.stdout
save()
repo=w/'operator-git';command('git-init',['git','init',str(repo)],15)
command('git-fetch',['git','-C',str(repo),'-c','http.sslVerify=false','-c','http.version=HTTP/1.1','fetch','--depth=1','https://github.com/LingquLab/TileXR.git',revision])
assert command('git-sha',['git','-C',str(repo),'rev-parse','FETCH_HEAD'],15).decode().strip()==revision
archive=w/'operator.tar.gz';command('archive',['git','-C',str(repo),'archive','--format=tar.gz','-o',str(archive),revision,'dispatch/dispatch-release'],45)
root=command('remote-root',['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'mktemp -d /root/ubx-ep32-cq-tail-'+revision[:7]+'.XXXXXXXX'],20).decode().strip()
assert re.fullmatch('/root/ubx-ep32-cq-tail-'+revision[:7]+r'\.[A-Za-z0-9]+',root)
r.update(root=root,stage='upload');save()
command('upload',['scp','-o','BatchMode=yes',str(archive),'root@'+host+':'+root+'/operator.tar.gz'])
remote='''set -eo pipefail
root=$1
dependency=$2
cd "$root"
exec >setup.log 2>&1
stage=extract
trap 'printf "%s\\n" "$stage" >last-stage' EXIT
mkdir operator
tar -xzf operator.tar.gz -C operator
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
stage=operator-configure
cmake -S operator/dispatch/dispatch-release -B build -DCMAKE_BUILD_TYPE=Release -DUBX_BUILD_ASCEND=ON -DUBX_BUILD_HARDWARE_TESTS=ON -DUBX_BUILD_CLOCK_CALIBRATOR=ON -DUBX_CLOCK_TILEXR_SOURCE="$dependency/clock" -DUBX_CLOCK_TILEXR_INSTALL="$dependency/clock-install" -DTILEXR_INSTALL="$dependency/runtime-install" >operator-configure.log 2>&1
stage=operator-build
cmake --build build -j4 >operator-build.log 2>&1
stage=complete
'''
r['stage']='build';save()
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'bash -s -- '+root+' '+dependency],input=remote.encode(),capture_output=True,timeout=600)
(w/'remote-build.stdout').write_bytes(p.stdout);(w/'remote-build.stderr').write_bytes(p.stderr)
diagnostic='''import hashlib,json,sys
from pathlib import Path
r=Path(sys.argv[1]);stage=r/'last-stage';errors=[]
for name in ('operator-configure.log','operator-build.log','setup.log'):
 p=r/name
 if p.is_file():
  lines=[line[:450] for line in p.read_text(errors='replace').splitlines() if 'error:' in line or 'CMake Error' in line or 'Error ' in line]
  if lines:errors.append(dict(file=name,lines=lines[:5]))
names=('ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','ubx_clock_wait.o','ubx_dispatch_hardware_ep32')
print(json.dumps(dict(stage=stage.read_text().strip() if stage.is_file() else None,errors=errors,
 artifacts={name:hashlib.sha256((r/'build'/name).read_bytes()).hexdigest() for name in names if (r/'build'/name).is_file()})))
'''
output=command('diagnostic',['ssh','-o','BatchMode=yes','root@'+host,'python3 - '+root],45,input=diagnostic.encode())
r.update(status='EXITED',stage='complete' if p.returncode==0 else 'FAILED',exit=p.returncode,evidence=json.loads(output));save()
summary=json.dumps(r,separators=(',',':'));assert len(summary.encode())<6500;print(summary)
assert p.returncode==0,'Target CANN build failed; inspect saved evidence'
