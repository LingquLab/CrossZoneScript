"""Recover previous results, inspect baseline records, and compile standalone TileXR MEM."""
import base64
import contextlib
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import tempfile

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
revision='f97c02867c450c66318ab9046a62079ff6f4c113'
destination=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
destination.mkdir(exist_ok=True,parents=True)
# Read saved results; do not restart the failed batch.
with contextlib.redirect_stdout(io.StringIO()) as output:
    runpy.run_path(str(folder.parent/'ep_transport_direction/observe_active_green.py'),run_name='__main__')
prior=json.loads(output.getvalue())
(destination/'previous-batches.json').write_text(json.dumps(prior,indent=2),encoding='utf-8')
git=['git','-c','core.autocrlf=false','-c','core.eol=lf']
clone=None
for candidate in sorted(Path(tempfile.gettempdir()).glob('tilexr-independent-mem-*')):
    if not (candidate/'.git').is_dir():continue
    r=subprocess.run(git+['rev-parse','HEAD'],cwd=candidate,capture_output=True,text=True,timeout=15)
    origin=subprocess.run(git+['remote','get-url','origin'],cwd=candidate,capture_output=True,text=True,timeout=15)
    if r.returncode==0 and r.stdout.strip()==revision and origin.returncode==0 and origin.stdout.strip()=='https://github.com/LingquLab/TileXR.git':
        clone=candidate;break
if clone is None:
    clone=Path(tempfile.mkdtemp(prefix='tilexr-independent-mem-'))
    r=subprocess.run(git+['clone','--depth','1','--branch','feat/independent-mem-peer-probe-4abdd6b8',
        'https://github.com/LingquLab/TileXR.git',str(clone)],capture_output=True,timeout=150)
    assert r.returncode==0,'TileXR source clone failed'
if subprocess.check_output(git+['rev-parse','HEAD'],cwd=clone,text=True).strip()!=revision:
    r=subprocess.run(git+['fetch','--depth','1','origin',revision],cwd=clone,capture_output=True,timeout=100)
    assert r.returncode==0,'Pinned TileXR fetch failed'
    r=subprocess.run(git+['checkout','--detach',revision],cwd=clone,capture_output=True,timeout=30)
    assert r.returncode==0
r=subprocess.run(git+['submodule','update','--init','--depth','1','3rdparty/spdlog'],cwd=clone,capture_output=True,timeout=150)
assert r.returncode==0,'Pinned spdlog fetch failed'
packed=io.BytesIO()
with tarfile.open(fileobj=packed,mode='w:gz',dereference=True) as archive:
    for name in ['CMakeLists.txt','LICENSE','src/comm','src/profiling','src/cmake','src/common',
                 'include','examples/profiling','tests/memory/peer_send','3rdparty/spdlog/include']:
        archive.add(clone/name,arcname=name)
blob=packed.getvalue();assert len(blob)<8*1024*1024
payload=json.dumps(dict(revision=revision,archive=base64.b64encode(blob).decode()))
build64=base64.b64encode((folder/'build_node.py').read_bytes()).decode()
inventory64=base64.b64encode((folder/'inventory_node.py').read_bytes()).decode()
remote='''import base64,concurrent.futures,json,shlex,subprocess
from pathlib import Path
stage=Path('/dev/shm/tilexr-independent-mem-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
payload=PAYLOAD
build64=BUILD64
inventory64=INVENTORY64
def inventory(suffix):
 code='import base64;exec(base64.b64decode('+repr(inventory64)+'))'
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),
  'python3 -c '+shlex.quote(code)+' '+str(suffix)],capture_output=True,text=True,timeout=55)
 (stage/('inventory-%d.stdout.log'%suffix)).write_text(p.stdout)
 (stage/('inventory-%d.stderr.log'%suffix)).write_text(p.stderr)
 if p.returncode:return dict(host=suffix,read_exit=p.returncode)
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:hosts=list(pool.map(inventory,[57,58]))
code='import base64;exec(base64.b64decode('+repr(build64)+'))'
command='docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',command],
 input=payload,capture_output=True,text=True,timeout=420)
(stage/'build.stdout.log').write_text(p.stdout);(stage/'build.stderr.log').write_text(p.stderr)
try:build=json.loads(p.stdout)
except ValueError:build=dict(status='MISSING_RECEIPT',remote_exit=p.returncode,errors=p.stderr.splitlines()[-4:])
record=dict(read_only_inventory=True,npu_started=False,hosts=hosts,build=build,remote_exit=p.returncode)
(stage/'result.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
'''.replace('PAYLOAD',repr(payload)).replace('BUILD64',repr(build64)).replace('INVENTORY64',repr(inventory64))
compile(remote,'tilexr-independent-prepare','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=510))
record['previous_batches']=prior['batches']
(destination/'prepare-v1.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(destination/'prepare-v1.json')
print(json.dumps(record))
if record['build'].get('status')!='PREPARED':raise SystemExit(1)
