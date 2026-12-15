"""Fetch immutable source and build in an isolated directory without NPU launches."""
import hashlib,json,os,shlex,shutil,subprocess,tarfile
from pathlib import Path
REV='9c124044f70771a50bcc3ac1f5bc7464e34535dd'
REMOTE='/dev/shm/codex-megamoe-ep64-countmetaphase-bs256-20261215'
OLD='/home/codex-megamoe-ep64-843-20261214'
ROOT=Path.cwd()/'countmetaphase-build';ROOT.mkdir(exist_ok=True)
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
SSH=str(native) if native.is_file() else shutil.which('ssh')
def run(argv,label,timeout=180,**kw):
 p=subprocess.run(argv,capture_output=True,timeout=timeout,**kw)
 (ROOT/(label+'.stdout')).write_bytes(p.stdout);(ROOT/(label+'.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,'Failed '+label+'; logs retained green-local'
 return p.stdout
repo=ROOT/'candidate'
assert not repo.exists(),'Inspect prior preparation before retry'
env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='Never')
run(['git','-c','core.longpaths=true','clone','--depth','1','--no-checkout','--single-branch','--branch','codex/dispatch-count-metadata-phase-profile','https://github.com/SilentEmotion/DeepGEMM-Ascend-private.git',str(repo)],'clone',240,env=env)
run(['git','-c','core.longpaths=true','-C',str(repo),'checkout','--detach',REV],'checkout',env=env)
run(['git','-c','core.longpaths=true','-C',str(repo),'submodule','update','--init','--recursive'],'submodules',240,env=env)
assert run(['git','-c','core.longpaths=true','-C',str(repo),'rev-parse','HEAD'],'head',env=env).decode().strip()==REV
assert not run(['git','-c','core.longpaths=true','-C',str(repo),'status','--porcelain'],'status',env=env).strip()
archive=ROOT/'source.tar.gz'
with tarfile.open(archive,'w:gz',format=tarfile.GNU_FORMAT) as t:
 for p in sorted(repo.rglob('*')):
  rel=p.relative_to(repo)
  if '.git' in rel.parts or not p.is_file():continue
  assert not p.is_symlink()
  t.add(p,arcname=rel.as_posix(),recursive=False)
sha=hashlib.sha256(archive.read_bytes()).hexdigest()
headers={p.relative_to(repo).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in (repo/'deep_gemm/include').rglob('*.hpp')}
code=r'''
import hashlib,json,os,subprocess,sys,tarfile
from pathlib import Path
r=Path(REMOTE);assert not r.exists(),'Build directory exists; inspect before retry'
r.mkdir();(r/'source').mkdir();(r/'tmp').mkdir()
a=r/'source.tar.gz';a.write_bytes(sys.stdin.buffer.read());assert hashlib.sha256(a.read_bytes()).hexdigest()==SHA
with tarfile.open(a) as t:
 for m in t:
  p=Path(m.name);assert m.isfile() and not p.is_absolute() and '..' not in p.parts
  dst=r/'source'/p;dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(t.extractfile(m).read());dst.chmod(m.mode&0o777)
actual={p.relative_to(r/'source').as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in (r/'source/deep_gemm/include').rglob('*.hpp')}
assert actual==HEADERS
prefix=Path(OLD)/'gcc14';compilers=list((prefix/'bin').glob('*-g++'));assert len(compilers)==1
cxx=compilers[0];cc=cxx.with_name(cxx.name[:-3]+'gcc')
sdk='/usr/local/Ascend/cann-9.3.0'
includes=Path(OLD)/'host-includes-elfutils';assert (includes/'elfutils/libdwfl.h').is_file()
env=dict(os.environ,CPLUS_INCLUDE_PATH=str(includes),CXX=str(cxx),CC=str(cc),PATH=str(prefix/'bin')+':'+os.environ['PATH'],MAX_JOBS='2',DG_USE_LOCAL_VERSION='0',ASCEND_HOME_PATH=sdk,ASCEND_TOOLKIT_HOME=sdk,TMPDIR=str(r/'tmp'),PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',LD_LIBRARY_PATH=str(prefix/'lib')+':'+sdk+'/lib64:'+os.environ.get('LD_LIBRARY_PATH',''))
(r/'build-started.json').write_text(json.dumps(dict(revision=REV,pid=os.getpid())))
with (r/'build.log').open('wb') as out:
 p=subprocess.run(['/usr/local/python3.12.13/bin/python3','setup.py','build_ext','--inplace'],cwd=r/'source',env=env,stdout=out,stderr=subprocess.STDOUT,timeout=600)
assert p.returncode==0,'Build failed, inspect build.log'
ext=list((r/'source/deep_gemm').glob('_C*.so'));assert len(ext)==1
result=dict(status='PASS',revision=REV,source_archive_sha256=SHA,extension_sha256=hashlib.sha256(ext[0].read_bytes()).hexdigest(),header_count=len(actual),headers=actual,root=str(r),npu_workload_started=False)
(r/'build-result.json').write_text(json.dumps(result,indent=2));print(json.dumps({k:v for k,v in result.items() if k!='headers'}))
'''
code='\n'.join(k+'='+repr(v) for k,v in dict(REMOTE=REMOTE,OLD=OLD,REV=REV,SHA=sha,HEADERS=headers).items())+'\n'+code
argv=[SSH,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=15','ep64-57','docker exec -i deepep_test python3 -c '+shlex.quote(code)]
with archive.open('rb') as stream: output=run(argv,'build57',720,stdin=stream)
result=json.loads([s for s in output.decode().splitlines() if s.startswith('{')][-1]);assert result['revision']==REV
(ROOT/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

# All downstream deployment is conditional on the successful build above.
import concurrent.futures,hashlib,json,os,shlex,shutil,subprocess
from pathlib import Path
REV='9c124044f70771a50bcc3ac1f5bc7464e34535dd'
EXT='set_from_build_result'
REMOTE='/dev/shm/codex-megamoe-ep64-countmetaphase-bs256-20261215'
OLD='/home/codex-megamoe-ep64-843-20261214'
ROOT=Path.cwd()/'countmetaphase-build';assert ROOT.is_dir()
EXT=json.loads((ROOT/'result.json').read_text())['extension_sha256']
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
SSH=str(native) if native.is_file() else shutil.which('ssh')
def argv(alias,cmd):return [SSH,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=15',alias,cmd]
def call(alias,code,label,timeout=180,stdin=None):
 code='\n'.join(k+'='+repr(v) for k,v in dict(REV=REV,EXT=EXT,REMOTE=REMOTE,OLD=OLD).items())+'\n'+code
 p=subprocess.run(argv(alias,'docker exec '+('-i ' if stdin else '')+'deepep_test python3 -c '+shlex.quote(code)),stdin=stdin,capture_output=True,timeout=timeout)
 (ROOT/(label+'.stdout')).write_bytes(p.stdout);(ROOT/(label+'.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,'Failed '+label+'; logs retained'
 return json.loads([x for x in p.stdout.decode().splitlines() if x.startswith('{')][-1])
PACKAGE=r'''
import hashlib,io,json,tarfile
from pathlib import Path
r=Path(REMOTE);result=json.loads((r/'build-result.json').read_text());assert result['revision']==REV
ext=list((r/'source/deep_gemm').glob('_C*.so'));assert len(ext)==1
assert hashlib.sha256(ext[0].read_bytes()).hexdigest()==EXT
archive=r/'runtime-inline512.tar.gz';assert not archive.exists()
files={}
with tarfile.open(archive,'w:gz',format=tarfile.GNU_FORMAT) as out:
 def add(name,body):
  info=tarfile.TarInfo(name);info.size=len(body);info.mode=0o644;out.addfile(info,io.BytesIO(body));files[name]=hashlib.sha256(body).hexdigest()
 with tarfile.open(r/'source.tar.gz') as src:
  for m in src:
   assert m.isfile();add('source/'+m.name,src.extractfile(m).read())
 add('source/deep_gemm/'+ext[0].name,ext[0].read_bytes())
 for name in ('libstdc++.so.6','libgcc_s.so.1'):add('compiler-runtime/'+name,(Path(OLD)/'runtime/compiler-runtime'/name).read_bytes())
 body=json.dumps(dict(revision=REV,extension_sha256=EXT,headers=result['headers'],files=files)).encode()
 info=tarfile.TarInfo('manifest.json');info.size=len(body);out.addfile(info,io.BytesIO(body))
print(json.dumps(dict(path=str(archive),bytes=archive.stat().st_size,sha256=hashlib.sha256(archive.read_bytes()).hexdigest())))
'''
DEPLOY=r'''
import hashlib,json,os,subprocess,sys,tarfile
from pathlib import Path
r=Path(REMOTE);r.mkdir(exist_ok=True);runtime=r/'runtime'
assert not runtime.exists(),'Deployment exists, inspect state'
a=r/'runtime-incoming.tar.gz';assert not a.exists()
a.write_bytes(sys.stdin.buffer.read());assert a.stat().st_size==SIZE and hashlib.sha256(a.read_bytes()).hexdigest()==SHA
runtime.mkdir()
with tarfile.open(a) as t:
 for m in t:
  p=Path(m.name);assert m.isfile() and not p.is_absolute() and '..' not in p.parts
  dst=runtime/p;dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(t.extractfile(m).read());dst.chmod(m.mode&0o777)
manifest=json.loads((runtime/'manifest.json').read_text());assert manifest['revision']==REV and manifest['extension_sha256']==EXT
for name,sha in manifest['files'].items():assert hashlib.sha256((runtime/name).read_bytes()).hexdigest()==sha,name
headers={p.relative_to(runtime/'source').as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in (runtime/'source/deep_gemm/include').rglob('*.hpp')};assert headers==manifest['headers']
sdk='/usr/local/Ascend/cann-9.3.0'
scratch=r/'import-scratch';scratch.mkdir(exist_ok=True)
env=dict(os.environ,TMPDIR=str(scratch),ASCEND_PROCESS_LOG_PATH=str(scratch),ASCEND_WORK_PATH=str(scratch),ASCEND_HOME_PATH=sdk,ASCEND_TOOLKIT_HOME=sdk,PYTHONPATH=str(runtime/'source'),PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',LD_LIBRARY_PATH=str(runtime/'compiler-runtime')+':'+sdk+'/lib64:'+os.environ.get('LD_LIBRARY_PATH',''))
code="import json,hashlib;from pathlib import Path;import torch,torch_npu,deep_gemm as dg;print(json.dumps(dict(extension_sha256=hashlib.sha256(Path(dg._C.__file__).read_bytes()).hexdigest(),torch=torch.__version__,torch_npu=torch_npu.__version__)))"
p=subprocess.run(['/usr/local/python3.12.13/bin/python3','-c',code],cwd=runtime/'source',env=env,capture_output=True,text=True,timeout=60)
(r/'import.stdout').write_text(p.stdout);(r/'import.stderr').write_text(p.stderr);assert p.returncode==0,'Import failed'
imported=json.JSONDecoder().raw_decode(p.stdout[p.stdout.index('{"extension_sha256"'):])[0];assert imported['extension_sha256']==EXT
result=dict(status='PASS',revision=REV,header_count=len(headers),archive_sha256=SHA,**imported)
(r/'runtime-ready.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''
package=call('ep64-57',PACKAGE,'package')
a=ROOT/'runtime-inline512.tar.gz'
with a.open('wb') as out,(ROOT/'download.stderr').open('wb') as err:
 p=subprocess.run(argv('ep64-57','docker exec deepep_test cat '+package['path']),stdout=out,stderr=err,timeout=240)
assert p.returncode==0 and a.stat().st_size==package['bytes'] and hashlib.sha256(a.read_bytes()).hexdigest()==package['sha256']
def one(n):
 with a.open('rb') as stream:
  result=call('ep64-'+str(n),'SHA='+repr(package['sha256'])+'\nSIZE='+str(package['bytes'])+'\n'+DEPLOY,'deploy-'+str(n),300,stream)
 return dict(alias='ep64-'+str(n),**result)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool: rows=list(pool.map(one,range(57,65)))
(ROOT/'deployment.json').write_text(json.dumps(rows,indent=2));print(json.dumps(dict(status='PASS',hosts=rows,npu_workload_started=False)))
