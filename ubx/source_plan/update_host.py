"""Install the pinned final-header verifier fix and rebuild only the hardware worker."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
n=Path(cfg['namespace']);assert re.fullmatch(r'ep32-source-plan-[a-z0-9-]+',str(n))
revision=cfg['revision'];assert re.fullmatch(r'[0-9a-f]{40}',revision)
s=json.loads((n/'prepare-state.json').read_text());b=json.loads((n/'device-binding.json').read_text())
assert s['revision']==b['revision']=='00ed054596a0a293d89093adcfdd58a174b4fbe9'
receipt=n/'host-fix-state.json';assert not receipt.exists(),'Inspect retained update before repeating'
r=dict(revision=revision,kernel_revision=s['revision'],stage='fetch',status='RUNNING')
def save():receipt.write_text(json.dumps(r,indent=2),encoding='utf-8')
save()
w=Path(s['green_work']);repo=w/'host-fix-git'
def command(name,args,timeout=150):
 p=subprocess.run(args,capture_output=True,timeout=timeout)
 (n/(name+'.stdout')).write_bytes(p.stdout);(n/(name+'.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,name+' failed; inspect saved evidence'
 return p.stdout
command('host-fix-init',['git','init',str(repo)],15)
command('host-fix-fetch',['git','-C',str(repo),'-c','http.sslVerify=false','-c','http.version=HTTP/1.1','fetch','--depth=1','https://github.com/LingquLab/TileXR.git',revision])
assert command('host-fix-sha',['git','-C',str(repo),'rev-parse','FETCH_HEAD'],15).decode().strip()==revision
archive=w/'host-fix.tar.gz'
command('host-fix-archive',['git','-C',str(repo),'archive','--format=tar.gz','-o',str(archive),revision,
 'dispatch/dispatch-release/tests/hardware/dispatch_hardware.cpp','dispatch/dispatch-release/tests/hardware/dispatch_fixture.h'],45)
r['stage']='host-build';save()
remote='''set -eo pipefail
root=$1
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1
export LD_LIBRARY_PATH="$root/runtime-install/lib:$root/runtime-install/lib64:${LD_LIBRARY_PATH:-}"
python3 - "$root" <<'BEFORE'
import hashlib,json,sys
from pathlib import Path
r=Path(sys.argv[1]);names=('ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','ubx_clock_wait.o')
(r/'host-fix-before.json').write_text(json.dumps({name:hashlib.sha256((r/'build'/name).read_bytes()).hexdigest() for name in names}))
BEFORE
tar -xzf "$root/host-fix.tar.gz" -C "$root/operator"
cmake --build "$root/build" --target ubx_dispatch_hardware_ep32 -j4 >"$root/host-fix-build.log" 2>&1
python3 - "$root" <<'AFTER'
import hashlib,json,sys
from pathlib import Path
r=Path(sys.argv[1]);before=json.loads((r/'host-fix-before.json').read_text())
after={name:hashlib.sha256((r/'build'/name).read_bytes()).hexdigest() for name in before}
assert before==after,'Device objects changed during verifier rebuild'
print(json.dumps(dict(device_binaries_unchanged=True,hashes=after,worker_sha256=hashlib.sha256((r/'build/ubx_dispatch_hardware_ep32').read_bytes()).hexdigest())))
AFTER
'''
def update(item):
 host,entry=item;root=entry['root']
 command(host+'-host-fix-upload',['scp','-o','BatchMode=yes',str(archive),'root@'+host+':'+root+'/host-fix.tar.gz'])
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'bash -s -- '+root],input=remote.encode(),capture_output=True,timeout=240)
 (n/(host+'-host-fix-build.stdout')).write_bytes(p.stdout);(n/(host+'-host-fix-build.stderr')).write_bytes(p.stderr)
 return dict(host=host,exit=p.returncode,evidence=json.loads(p.stdout) if p.returncode==0 else dict(error='Read retained host-fix-build.log'))
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(update,s['hosts'].items()))
r.update(status='EXITED',stage='complete' if all(x['exit']==0 for x in results) else 'FAILED',results=results);save()
assert all(x['exit']==0 for x in results),'Read retained host build diagnostics'
(n/'prepare-state-before-host-fix.json').write_text(json.dumps(s,indent=2),encoding='utf-8')
(n/'device-binding-before-host-fix.json').write_text(json.dumps(b,indent=2),encoding='utf-8')
s.update(revision=revision,test_harness_revision=revision,kernel_revision=r['kernel_revision'])
b.update(revision=revision,kernel_revision=r['kernel_revision'])
(n/'prepare-state.json').write_text(json.dumps(s,indent=2),encoding='utf-8')
(n/'device-binding.json').write_text(json.dumps(b,indent=2),encoding='utf-8')
print(json.dumps(r,separators=(',',':')))
