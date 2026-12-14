"""Transfer the verified offline bundle, then build in the existing ep64-57 container."""
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
from prepare_843 import ROOT, REV, SSH

REMOTE = "/home/codex-megamoe-ep64-843-20261214"
SHA = "bf6553a4f6f2c2e43889bcd3730c77d4465ed4292ce773fbc4932c0fcbdcf6d1"
SIZE = 176291840
ARCHIVE = ROOT / "offline-build.tar"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def call(code, label, timeout, stdin=None):
    command = "docker exec " + ("-i " if stdin else "") + "deepep_test python3 -c " + shlex.quote(code)
    p = subprocess.run([SSH, "-T", "-o", "BatchMode=yes", "-o", "PasswordAuthentication=no",
                        "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
                        "-o", "ServerAliveCountMax=6", "ep64-57", command],
                       stdin=stdin, capture_output=True, timeout=timeout)
    (ROOT / (label + ".stdout")).write_bytes(p.stdout)
    (ROOT / (label + ".stderr")).write_bytes(p.stderr)
    assert p.returncode == 0, "Container phase failed: " + label + "; inspect saved logs"
    lines = [line for line in p.stdout.decode("utf-8", errors="replace").splitlines() if line.startswith("{")]
    assert lines, "Missing container phase receipt: " + label
    return json.loads(lines[-1])


PRECHECK = r'''
import hashlib,json,shutil
from pathlib import Path
r=Path(REMOTE)
r.mkdir(exist_ok=True)
marker=r/'owner.json'
identity=dict(revision=REV,purpose='megamoe64-843-20261214')
if marker.exists():assert json.loads(marker.read_text())==identity
else:marker.write_text(json.dumps(identity))
assert shutil.disk_usage(r).free>8*1024**3
assert not (r/'build-started.json').exists(),'Build already attempted; inspect receipts before replay'
p=r/'offline-build.tar'
print(json.dumps(dict(existing_archive_sha256=hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None)))
'''
TRANSFER = r'''
import hashlib,json,sys
from pathlib import Path
r=Path(REMOTE);p=r/'offline-build.tar.partial'
assert not p.exists(),'Partial transfer exists; inspect it before retrying'
h=hashlib.sha256();size=0
with p.open('xb') as out:
 while chunk:=sys.stdin.buffer.read(1024*1024):
  size+=len(chunk);assert size<=SIZE
  h.update(chunk);out.write(chunk)
assert size==SIZE and h.hexdigest()==SHA
p.rename(r/'offline-build.tar')
print(json.dumps(dict(transferred_bytes=size,sha256=h.hexdigest())))
'''
BUILD = r'''
import hashlib,json,os,subprocess,tarfile
from pathlib import Path
r=Path(REMOTE)
assert not (r/'build-started.json').exists(),'Build already attempted'
(r/'build-started.json').write_text(json.dumps(dict(revision=REV,pid=os.getpid())))
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  while b:=f.read(1024*1024):h.update(b)
 return h.hexdigest()
def extract(archive,dst):
 dst.mkdir(exist_ok=True)
 with tarfile.open(archive) as t:
  for m in t:
   path=Path(m.name)
   assert not path.is_absolute() and '..' not in path.parts and (m.isfile() or m.isdir())
   target=dst/path
   if m.isdir():target.mkdir(parents=True,exist_ok=True)
   else:
    target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('wb') as out:__import__('shutil').copyfileobj(t.extractfile(m),out)
    target.chmod(m.mode & 0o777)
def run(argv,label,timeout,env=None,cwd=None):
 with (r/(label+'.log')).open('wb') as out:
  p=subprocess.run([str(x) for x in argv],stdout=out,stderr=subprocess.STDOUT,timeout=timeout,env=env,cwd=cwd)
 assert p.returncode==0,'Failed '+label+'; inspect '+str(r/(label+'.log'))
archive=r/'offline-build.tar';assert digest(archive)==SHA
offline=r/'offline';extract(archive,offline)
manifest=json.loads((offline/'toolchain-manifest.json').read_text());assert manifest['revision']==REV
for p in manifest['packages']:assert digest(offline/'packages'/p['filename'])==p['sha256']
assert digest(offline/'source.tar.gz')==manifest['source_sha256']
assert digest(offline/'micromamba-linux.tar.bz2')==manifest['linux_bootstrap_sha256']
mamba=r/'micromamba'
with tarfile.open(offline/'micromamba-linux.tar.bz2') as t:mamba.write_bytes(t.extractfile('bin/micromamba').read())
mamba.chmod(0o755)
lock=r/'toolchain-explicit.txt'
lock.write_text('@EXPLICIT\n'+''.join((offline/'packages'/p['filename']).as_uri()+('#'+p['md5'] if p.get('md5') else '')+'\n' for p in manifest['packages']))
tmp=r/'tmp';tmp.mkdir(exist_ok=True)
env=dict(os.environ,TMPDIR=str(tmp),MAMBA_ROOT_PREFIX=str(r/'mamba-cache'),PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1')
prefix=r/'gcc14'
assert not prefix.exists(),'Partial compiler prefix exists'
run([mamba,'--no-rc','create','--offline','-y','-r',r/'mamba-cache','-p',prefix,'-f',lock],'install-toolchain',300,env)
compilers=sorted((prefix/'bin').glob('*-g++'));assert len(compilers)==1
cxx=compilers[0];cc=cxx.with_name(cxx.name[:-3]+'gcc');assert cc.is_file()
sdk=Path('/usr/local/Ascend/cann-9.3.0')
env.update(CXX=str(cxx),CC=str(cc),PATH=str(prefix/'bin')+':'+env['PATH'],MAX_JOBS='2',DG_USE_LOCAL_VERSION='0',
           LD_LIBRARY_PATH=str(prefix/'lib')+':'+str(sdk/'lib64')+':'+env.get('LD_LIBRARY_PATH',''))
test=r/'format.cpp';test.write_text('#include <format>\nint main(){return std::format("{}",7)=="7"?0:1;}\n')
run([cxx,'-std=c++20',test,'-o',r/'format-probe'],'compile-format',30,env)
run([r/'format-probe'],'run-format',15,env)
source=r/'source';assert not source.exists();extract(offline/'source.tar.gz',source)
run(['/usr/local/python3.12.13/bin/python3','setup.py','build_ext','--inplace'],'build-extension',600,env,source)
extensions=list((source/'deep_gemm').glob('_C*.so'));assert len(extensions)==1
run(['/usr/local/python3.12.13/bin/python3','-c','import deep_gemm; print(deep_gemm._C.__file__)'],'import-extension',60,env,source)
version=subprocess.run([str(cxx),'--version'],capture_output=True,text=True,timeout=10,env=env).stdout.splitlines()[0]
headers={str(p.relative_to(source)):digest(p) for p in (source/'deep_gemm/include').rglob('*.hpp')}
result=dict(status='PASS',revision=REV,container='deepep_test',host='ep64-57',root=str(r),compiler=str(cxx),compiler_version=version,
 extension=str(extensions[0]),extension_sha256=digest(extensions[0]),source_archive_sha256=manifest['source_sha256'],
 headers=headers,format_compile_and_run=True,npu_workload_started=False)
(r/'build-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''


def bind(code):
    return "REMOTE=" + repr(REMOTE) + "\nREV=" + repr(REV) + "\nSHA=" + repr(SHA) + "\nSIZE=" + str(SIZE) + "\n" + code


assert ARCHIVE.stat().st_size == SIZE and digest(ARCHIVE) == SHA
preflight = call(bind(PRECHECK), "build57-home-precheck", 30)
if preflight["existing_archive_sha256"] != SHA:
    assert preflight["existing_archive_sha256"] is None, "Different archive exists; do not overwrite"
    with ARCHIVE.open("rb") as stream:
        call(bind(TRANSFER), "build57-home-transfer", 600, stream)
result = call(bind(BUILD), "build57-home-result", 1100)
(ROOT / "container-build-result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps({key: value for key, value in result.items() if key != "headers"}))
