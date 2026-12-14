"""Package the verified build and distribute only its runtime to the eight containers."""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
from prepare_843 import ROOT, REV, SSH

REMOTE = "/home/codex-megamoe-ep64-843-20261214"
EXTENSION_SHA = "3da9b4eecccafc7f27e93af1294d1db5f92c0a6b3ebe1f6baa336edf6b397f46"


def ssh_args(alias, command):
    return [SSH, "-T", "-o", "BatchMode=yes", "-o", "PasswordAuthentication=no",
            "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=6", alias, command]


def call(alias, code, label, timeout, stdin=None):
    command = "docker exec " + ("-i " if stdin else "") + "deepep_test python3 -c " + shlex.quote(code)
    p = subprocess.run(ssh_args(alias, command), stdin=stdin, capture_output=True, timeout=timeout)
    (ROOT / (label + ".stdout")).write_bytes(p.stdout)
    (ROOT / (label + ".stderr")).write_bytes(p.stderr)
    assert p.returncode == 0, "Runtime deployment failed: " + label + "; inspect saved log"
    lines = [line for line in p.stdout.decode("utf-8", errors="replace").splitlines() if line.startswith("{")]
    assert lines, "Missing runtime receipt: " + label
    return json.loads(lines[-1])


PACKAGE = r'''
import copy,hashlib,io,json,tarfile
from pathlib import Path
r=Path(REMOTE);build=json.loads((r/'build-result.json').read_text());assert build['revision']==REV
extension=Path(build['extension']);assert hashlib.sha256(extension.read_bytes()).hexdigest()==EXTENSION_SHA
source=r/'offline/source.tar.gz';assert hashlib.sha256(source.read_bytes()).hexdigest()==build['source_archive_sha256']
files={};unpacked=0
target=r/'runtime843.tar.gz'
with tarfile.open(target,'w:gz') as out:
 with tarfile.open(source) as archive:
  for item in archive:
   assert item.isfile() or item.isdir()
   item=copy.copy(item);original=item.name;item.name='source/'+original
   if item.isfile():
    body=archive.extractfile(original).read();files[item.name]=hashlib.sha256(body).hexdigest();unpacked+=len(body)
    out.addfile(item,io.BytesIO(body))
   else:out.addfile(item)
 for path,name in [(extension,'source/deep_gemm/'+extension.name),
                   (r/'gcc14/lib/libstdc++.so.6','compiler-runtime/libstdc++.so.6'),
                   (r/'gcc14/lib/libgcc_s.so.1','compiler-runtime/libgcc_s.so.1')]:
  path=path.resolve();assert path.is_file()
  body=path.read_bytes();info=out.gettarinfo(str(path),arcname=name);assert info.isfile()
  out.addfile(info,io.BytesIO(body));files[name]=hashlib.sha256(body).hexdigest();unpacked+=len(body)
 manifest=dict(revision=REV,extension_sha256=EXTENSION_SHA,headers=build['headers'],files=files)
 body=json.dumps(manifest,indent=2).encode();info=tarfile.TarInfo('runtime-manifest.json');info.size=len(body)
 out.addfile(info,io.BytesIO(body))
result=dict(path=str(target),bytes=target.stat().st_size,unpacked_bytes=unpacked,sha256=hashlib.sha256(target.read_bytes()).hexdigest(),files=len(files))
(r/'runtime-package.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''
DEPLOY = r'''
import hashlib,json,os,shutil,subprocess,sys,tarfile
from pathlib import Path
r=Path(REMOTE);r.mkdir(exist_ok=True)
owner=r/'owner.json';identity=dict(revision=REV,purpose='megamoe64-843-20261214')
if owner.exists():assert json.loads(owner.read_text())==identity
else:owner.write_text(json.dumps(identity))
assert not (r/'runtime').exists(),'Runtime deployment already exists; inspect before replay'
assert shutil.disk_usage(r).free>UNPACKED+PACKAGE_SIZE+150*1024**2,'Insufficient task storage'
archive=r/'runtime843-incoming.tar.gz';assert not archive.exists(),'Prior incoming transfer exists'
h=hashlib.sha256();size=0
with archive.open('xb') as out:
 while body:=sys.stdin.buffer.read(1024*1024):
  size+=len(body);assert size<=PACKAGE_SIZE;h.update(body);out.write(body)
assert size==PACKAGE_SIZE and h.hexdigest()==PACKAGE_SHA
runtime=r/'runtime';runtime.mkdir()
with tarfile.open(archive) as t:
 for m in t:
  path=Path(m.name);assert not path.is_absolute() and '..' not in path.parts and (m.isfile() or m.isdir())
  p=runtime/path
  if m.isdir():p.mkdir(parents=True,exist_ok=True)
  else:
   p.parent.mkdir(parents=True,exist_ok=True)
   with p.open('wb') as out:shutil.copyfileobj(t.extractfile(m),out)
   p.chmod(m.mode&0o777)
manifest=json.loads((runtime/'runtime-manifest.json').read_text());assert manifest['revision']==REV
for name,sha in manifest['files'].items():assert hashlib.sha256((runtime/name).read_bytes()).hexdigest()==sha,name
headers={str(p.relative_to(runtime/'source')):hashlib.sha256(p.read_bytes()).hexdigest()
         for p in (runtime/'source/deep_gemm/include').rglob('*.hpp')}
assert headers==manifest['headers']
sdk=Path('/usr/local/Ascend/cann-9.3.0');tmp=r/'tmp';tmp.mkdir(exist_ok=True)
env=dict(os.environ,LD_LIBRARY_PATH=str(runtime/'compiler-runtime')+':'+str(sdk/'lib64')+':'+os.environ.get('LD_LIBRARY_PATH',''),
         PYTHONPATH=str(runtime/'source')+':'+str(runtime/'source/tests')+':'+os.environ.get('PYTHONPATH',''),
         PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',TMPDIR=str(tmp),OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')
code="import hashlib,json,pathlib,torch,torch_npu,deep_gemm; p=pathlib.Path(deep_gemm._C.__file__); print(json.dumps(dict(extension=str(p),extension_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),torch=torch.__version__,torch_npu=torch_npu.__version__)))"
p=subprocess.run(['/usr/local/python3.12.13/bin/python3','-c',code],capture_output=True,text=True,env=env,timeout=60,cwd=runtime/'source')
(r/'runtime-import.stdout').write_text(p.stdout);(r/'runtime-import.stderr').write_text(p.stderr)
assert p.returncode==0,'Runtime import failed; inspect saved output'
lines=[line for line in p.stdout.splitlines() if line.startswith('{')];assert lines
imported=json.loads(lines[-1]);assert imported['extension_sha256']==EXTENSION_SHA
result=dict(status='PASS',node=NODE,revision=REV,header_count=len(headers),verified_files=len(manifest['files']),
            archive_sha256=PACKAGE_SHA,runtime=str(runtime),free_bytes=shutil.disk_usage(r).free,**imported)
(r/'runtime-ready.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''


def bind(code, **extra):
    values = dict(REMOTE=REMOTE, REV=REV, EXTENSION_SHA=EXTENSION_SHA, **extra)
    return "\n".join(key + "=" + repr(value) for key, value in values.items()) + "\n" + code


verified = json.loads((ROOT / "container-build-result-verified.json").read_text())
assert verified["revision"] == REV and verified["extension_sha256"] == EXTENSION_SHA
package = call("ep64-57", bind(PACKAGE), "runtime-package", 90)
path = ROOT / "runtime843.tar.gz"
with path.open("wb") as out, (ROOT / "runtime-download.stderr").open("wb") as err:
    p = subprocess.run(ssh_args("ep64-57", "docker exec deepep_test cat " + package["path"]),
                       stdout=out, stderr=err, timeout=180)
assert p.returncode == 0 and path.stat().st_size == package["bytes"]
assert hashlib.sha256(path.read_bytes()).hexdigest() == package["sha256"]


def deploy(n):
    alias = "ep64-" + str(n)
    code = bind(DEPLOY, NODE=n - 57, PACKAGE_SHA=package["sha256"],
                PACKAGE_SIZE=package["bytes"], UNPACKED=package["unpacked_bytes"])
    with path.open("rb") as stream:
        return call(alias, code, alias + "-runtime", 240, stream)


with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    hosts = list(pool.map(deploy, range(57, 65)))
assert len(hosts) == 8 and all(row["status"] == "PASS" for row in hosts)
report = dict(status="PASS", revision=REV, package=package, hosts=hosts, npu_workload_started=False)
(ROOT / "runtime-deployment.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps(report))
