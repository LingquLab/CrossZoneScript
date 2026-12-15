"""Fetch immutable source and build in an isolated directory without NPU launches."""
import hashlib,json,os,shlex,shutil,subprocess,tarfile
from pathlib import Path
REV='bf7613129092225bb1c8fdd264b46621e502b9ce'
REMOTE='/home/codex-megamoe-ep64-bf76131-bs256-20261215'
OLD='/home/codex-megamoe-ep64-843-20261214'
ROOT=Path.cwd()/'inline512-build';ROOT.mkdir(exist_ok=True)
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
SSH=str(native) if native.is_file() else shutil.which('ssh')
def run(argv,label,timeout=180,**kw):
 p=subprocess.run(argv,capture_output=True,timeout=timeout,**kw)
 (ROOT/(label+'.stdout')).write_bytes(p.stdout);(ROOT/(label+'.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,'Failed '+label+'; logs retained green-local'
 return p.stdout
repo=ROOT/'candidate'
assert repo.is_dir(),'Existing candidate unavailable'
env=dict(os.environ,GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='Never')
run(['git','-C',str(repo),'config','core.longpaths','true'],'enable-longpaths',env=env)
assert run(['git','-C',str(repo),'rev-parse','HEAD'],'head-recovery',env=env).decode().strip()==REV
# Only restore tracked files in these task-owned submodules at their pinned revisions.
for name in ('clangd-ascend','deep-jit','magic_enum'):
 sub=repo/'third-party'/name
 run(['git','-C',str(sub),'config','core.longpaths','true'],'longpaths-'+name,env=env)
 run(['git','-C',str(sub),'restore','--source=HEAD','--worktree','.'],'restore-'+name,env=env)
run(['git','-c','core.longpaths=true','-C',str(repo),'submodule','update','--init','--recursive'],'submodules-recovery',240,env=env)
assert not run(['git','-c','core.longpaths=true','-C',str(repo),'status','--porcelain'],'status-recovery',env=env).strip()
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
env=dict(os.environ,CXX=str(cxx),CC=str(cc),PATH=str(prefix/'bin')+':'+os.environ['PATH'],MAX_JOBS='2',DG_USE_LOCAL_VERSION='0',ASCEND_HOME_PATH=sdk,ASCEND_TOOLKIT_HOME=sdk,TMPDIR=str(r/'tmp'),PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',LD_LIBRARY_PATH=str(prefix/'lib')+':'+sdk+'/lib64:'+os.environ.get('LD_LIBRARY_PATH',''))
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
