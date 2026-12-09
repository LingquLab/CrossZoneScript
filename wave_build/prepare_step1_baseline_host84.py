"""CPU-only frozen baseline preparation on .84; read-only source donor .188."""
import hashlib,json,runpy,shlex,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
ROOT='/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v1'
EXPORT=r'''
import hashlib,json,tarfile
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-gate0-baseline-p3-host188-bs256-v1/baseline-build')
p=json.loads((build/'prepare-receipt.json').read_text());assert p['status']=='PREPARED' and p['revision']=='048f743ef4330c1cce2d556aa4229b9a470a57a2'
source=Path(p['runtimes']['baseline']['source']);archive=build/'baseline-source-host84.tar.gz'
def allowed(item):
 parts=Path(item.name).parts
 if any(x in ('.git','build','dist','__pycache__','.native-build','.libs','_kernel_src') or x.endswith('.egg-info') for x in parts):return None
 if not item.isfile() and not item.isdir():return None
 if item.name.endswith(('.so','.pyc','.o','.whl')) or Path(item.name).name=='_build_info.json':return None
 return item
if not archive.exists():
 with tarfile.open(archive,'w:gz') as t:t.add(source,arcname='baseline-source',filter=allowed)
assert archive.stat().st_size<256*1024*1024
print(json.dumps(dict(path=str(archive),bytes=archive.stat().st_size,sha256=hashlib.sha256(archive.read_bytes()).hexdigest())))
'''
q=subprocess.run([*find_ssh('90.90.93.188'),'python3 -'],input=EXPORT,capture_output=True,text=True,timeout=300)
Path('baseline-export.stdout.log').write_text(q.stdout);Path('baseline-export.stderr.log').write_text(q.stderr);assert q.returncode==0,'Source export stopped; inspect logs'
a=json.loads(q.stdout);archive=Path('baseline-host84.tar.gz');assert not archive.exists()
with archive.open('wb') as f:q=subprocess.run([*find_ssh('90.90.93.188'),'cat -- '+shlex.quote(a['path'])],stdout=f,stderr=subprocess.PIPE,timeout=300)
assert q.returncode==0 and archive.stat().st_size==a['bytes'] and hashlib.sha256(archive.read_bytes()).hexdigest()==a['sha256']
RECEIVE=r'''
import hashlib,json,sys,tarfile
from pathlib import Path
root=Path(ROOT);assert not root.exists(),'Inspect existing Step1 state; do not replay';root.mkdir()
archive=root/'baseline-source.tar.gz';archive.write_bytes(sys.stdin.buffer.read(SIZE+1));assert archive.stat().st_size==SIZE and hashlib.sha256(archive.read_bytes()).hexdigest()==SHA
with tarfile.open(archive,'r:gz') as t:
 for m in t.getmembers():
  target=(root/m.name).resolve();assert target.is_relative_to(root)
  if m.isdir():target.mkdir(parents=True,exist_ok=True);continue
  assert m.isfile();target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(t.extractfile(m).read());target.chmod(m.mode&0o777)
prepared=Path('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1')
p=json.loads((prepared/'prepare-receipt.json').read_text());cfg=json.loads((prepared/'config.json').read_text());assert p['status']=='PREPARED' and p['revision']=='b9eaad13e11e2f47f369e5e5ff8e216842ddd126'
# Only source provenance is borrowed; rebuild with .84's own framework/toolkit.
p['runtimes']['baseline']=dict(source=str(root/'baseline-source'),revision='a58af67c438e689ee9de3e3348a3c2e519513834')
cfg.update(root=str(root/'donor'),python=p['runtimes']['wave']['python'],bs=256)
donor=root/'donor';donor.mkdir();(donor/'prepare-receipt.json').write_text(json.dumps(p,indent=2));(donor/'config.json').write_text(json.dumps(cfg,indent=2))
print(json.dumps(dict(status='SOURCE_PREPARED',device_launch=False,sdk=p['sdk'])))
'''
code='ROOT='+repr(ROOT)+'\nSIZE='+repr(a['bytes'])+'\nSHA='+repr(a['sha256'])+'\n'+RECEIVE
with archive.open('rb') as f:q=subprocess.run([*find_ssh('90.90.93.84'),'python3 -c '+shlex.quote(code)],stdin=f,capture_output=True,text=True,timeout=300)
Path('baseline-receive.stdout.log').write_text(q.stdout);Path('baseline-receive.stderr.log').write_text(q.stderr);assert q.returncode==0,'Source receive stopped; inspect logs'
d=json.loads(q.stdout)
code='BUILD='+repr(dict(host='90.90.93.84',root=ROOT+'/baseline-build',old=ROOT+'/donor',sdk=d['sdk']))+'\nOVERLAY='+repr(json.loads((HERE/'baseline-clockv2-source-overlay.json').read_text()))+'\n'+(HERE/'prepare_gate0_baseline_host188_remote.py').read_text()
q=subprocess.run([*find_ssh('90.90.93.84'),'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
Path('baseline-build.stdout.log').write_text(q.stdout);Path('baseline-build.stderr.log').write_text(q.stderr)
if q.returncode:
 try:p=json.loads(q.stdout);detail={k:p.get(k) for k in ['status','phase','error_type']}
 except ValueError:detail=dict(status='READ_SAVED_BUILD_LOGS')
 raise AssertionError('Baseline build stopped: '+json.dumps(detail))
p=json.loads(q.stdout);assert p['status']=='PREPARED';print(json.dumps(dict(status='PREPARED',host='90.90.93.84',device_launch=False,root=ROOT,revision=p['revision'],checks=p['checks']),separators=(',',':')))
