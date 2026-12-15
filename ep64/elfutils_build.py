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
archive=ROOT/'source.tar.gz'
sha=hashlib.sha256(archive.read_bytes()).hexdigest()
headers={p.relative_to(repo).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in (repo/'deep_gemm/include').rglob('*.hpp')}
code="import hashlib,json,os,subprocess\nfrom pathlib import Path\nr=Path(REMOTE)\nassert (r/'build-started.json').is_file() and not (r/'build-result.json').exists()\nfor p in Path('/proc').glob('[0-9]*/cwd'):\n try:\n  if p.resolve()==r/'source':\n   assert p.parent.joinpath('comm').read_text().strip() not in ('ninja','cc1plus','g++','python3'),'Build still active'\n except (FileNotFoundError,PermissionError):pass\nassert hashlib.sha256((r/'source.tar.gz').read_bytes()).hexdigest()==SHA\nactual={p.relative_to(r/'source').as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in (r/'source/deep_gemm/include').rglob('*.hpp')}\nassert actual==HEADERS\nprefix=Path(OLD)/'gcc14';compilers=list((prefix/'bin').glob('*-g++'));assert len(compilers)==1\ncxx=compilers[0];cc=cxx.with_name(cxx.name[:-3]+'gcc')\nsdk='/usr/local/Ascend/cann-9.3.0'\nincludes=Path(OLD)/'host-includes-elfutils';assert (includes/'elfutils/libdwfl.h').is_file()\nenv=dict(os.environ,CPLUS_INCLUDE_PATH=str(includes),CXX=str(cxx),CC=str(cc),PATH=str(prefix/'bin')+':'+os.environ['PATH'],MAX_JOBS='2',DG_USE_LOCAL_VERSION='0',ASCEND_HOME_PATH=sdk,ASCEND_TOOLKIT_HOME=sdk,TMPDIR=str(r/'tmp'),PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',LD_LIBRARY_PATH=str(prefix/'lib')+':'+sdk+'/lib64:'+os.environ.get('LD_LIBRARY_PATH',''))\n(r/'build-started.json').write_text(json.dumps(dict(revision=REV,pid=os.getpid())))\nwith (r/'build-elfutils.log').open('wb') as out:\n p=subprocess.run(['/usr/local/python3.12.13/bin/python3','setup.py','build_ext','--inplace'],cwd=r/'source',env=env,stdout=out,stderr=subprocess.STDOUT,timeout=600)\nassert p.returncode==0,'Build failed, inspect build.log'\next=list((r/'source/deep_gemm').glob('_C*.so'));assert len(ext)==1\nresult=dict(status='PASS',revision=REV,source_archive_sha256=SHA,extension_sha256=hashlib.sha256(ext[0].read_bytes()).hexdigest(),header_count=len(actual),headers=actual,root=str(r),npu_workload_started=False)\n(r/'build-result.json').write_text(json.dumps(result,indent=2));print(json.dumps({k:v for k,v in result.items() if k!='headers'}))\n"
code='\n'.join(k+'='+repr(v) for k,v in dict(REMOTE=REMOTE,OLD=OLD,REV=REV,SHA=sha,HEADERS=headers).items())+'\n'+code
argv=[SSH,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=15','ep64-57','docker exec deepep_test python3 -c '+shlex.quote(code)]
output=run(argv,'build57-elfutils',720)
result=json.loads([s for s in output.decode().splitlines() if s.startswith('{')][-1]);assert result['revision']==REV
(ROOT/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
