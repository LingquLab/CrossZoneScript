"""Build and stage the requested TileXR revision; keep the entire preparation CPU-only."""
import base64, io, json, subprocess, sys, tarfile, tempfile
from pathlib import Path
folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
revision='162582b7a40c9b1b2fe972e07b14c0ecc219754b'
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-p2plat-162582-20261216');base.mkdir(exist_ok=True,parents=True)
clone=Path(tempfile.mkdtemp(prefix='tilexr-p2plat-162582-'))
git=['git','-c','core.autocrlf=false','-c','core.eol=lf']
for argv in [git+['clone','--depth','1','--branch','feat/ep16-mem-send-bench','https://github.com/LingquLab/TileXR.git',str(clone)],git+['-C',str(clone),'fetch','--depth','1','origin',revision],git+['-C',str(clone),'checkout','--detach',revision],git+['-C',str(clone),'submodule','update','--init','--depth','1','3rdparty/spdlog']]:
 p=subprocess.run(argv,capture_output=True,timeout=150);assert p.returncode==0,'Pinned source preparation failed'
assert subprocess.check_output(git+['-C',str(clone),'rev-parse','HEAD'],text=True).strip()==revision
blob=io.BytesIO()
with tarfile.open(fileobj=blob,mode='w:gz',dereference=True) as archive:
 for name in ['cmake','CMakeLists.txt','LICENSE','src/comm','src/diagnostics','src/profiling','src/cmake','src/common','include','tools/straggler','examples/profiling','tests/memory/ep16_comm_bench','3rdparty/spdlog/include']:
  archive.add(clone/name,arcname=name)
assert len(blob.getvalue())<8*1024*1024
payload=json.dumps(dict(revision=revision,archive=base64.b64encode(blob.getvalue()).decode()))
remote='''import base64,json,shlex,subprocess
from pathlib import Path
stage=Path('/dev/shm/tilexr-p2plat-prepare-4abdd6b8-v2');stage.mkdir(exist_ok=False)
code='import base64;exec(base64.b64decode('+repr(BUILD64)+'))'
command=shlex.join(['docker','exec','-i','deepep_test','/usr/local/python3.12.13/bin/python3','-c',code])
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',command],input=PAYLOAD,capture_output=True,text=True,timeout=470)
(stage/'build.stdout.log').write_text(p.stdout);(stage/'build.stderr.log').write_text(p.stderr)
try:r=json.loads(p.stdout)
except ValueError:r=dict(status='MISSING_RECEIPT',remote_exit=p.returncode,stderr_tail=p.stderr[-250:])
(stage/'result.json').write_text(json.dumps(r,indent=2));print(json.dumps(r))
if p.returncode or r.get('status')!='PREPARED':raise SystemExit(1)
'''.replace('BUILD64',repr(base64.b64encode((folder/'resume_build_node.py').read_bytes()).decode())).replace('PAYLOAD',repr(payload))
compile(remote,'p2plat-prepare','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=510))
(base/'prepare-v2.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(base/'prepare-v2.json');print(json.dumps(record))
if record.get('status')!='PREPARED':raise SystemExit(1)
