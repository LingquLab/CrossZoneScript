"""Restore archive files whose retained PAX paths omitted the source prefix."""
import concurrent.futures
import json
from pathlib import Path
import shlex
import subprocess
from prepare_843 import ROOT, REV, SSH

REMOTE = "/home/codex-megamoe-ep64-843-20261214"
PACKAGE_SHA = "b2a5edb48c198216ccb6857d5ea8061f5a7edb9a157a4f06186343725bbf8bb0"
EXTENSION_SHA = "3da9b4eecccafc7f27e93af1294d1db5f92c0a6b3ebe1f6baa336edf6b397f46"
CODE = r'''
import hashlib,json,os,subprocess,tarfile
from pathlib import Path
r=Path(REMOTE);runtime=r/'runtime';archive=r/'runtime843-incoming.tar.gz'
assert json.loads((r/'owner.json').read_text())==dict(revision=REV,purpose='megamoe64-843-20261214')
assert hashlib.sha256(archive.read_bytes()).hexdigest()==PACKAGE_SHA
assert not (r/'runtime-ready.json').exists(),'Runtime already validated; inspect saved receipt'
with (r/'runtime-path-repair-started.json').open('x') as out:json.dump(dict(pid=os.getpid(),revision=REV),out)
manifest=json.loads((runtime/'runtime-manifest.json').read_text())
assert manifest['revision']==REV and manifest['extension_sha256']==EXTENSION_SHA
repairs=[]
with tarfile.open(archive) as t:
 for name,expected in manifest['files'].items():
  path=Path(name);assert not path.is_absolute() and '..' not in path.parts
  target=runtime/path
  if target.is_file():
   assert hashlib.sha256(target.read_bytes()).hexdigest()==expected,name
   continue
  assert not target.exists() and name.startswith('source/'),name
  original=name[len('source/'):]
  member=t.getmember(original)
  assert member.isfile() and member.pax_headers.get('path')==original,'Missing file is not the diagnosed PAX path case'
  body=t.extractfile(member).read();assert hashlib.sha256(body).hexdigest()==expected,name
  target.parent.mkdir(parents=True,exist_ok=True)
  with target.open('xb') as out:out.write(body)
  target.chmod(member.mode&0o777)
  repairs.append(name)
for name,expected in manifest['files'].items():assert hashlib.sha256((runtime/name).read_bytes()).hexdigest()==expected,name
headers={str(p.relative_to(runtime/'source')):hashlib.sha256(p.read_bytes()).hexdigest()
         for p in (runtime/'source/deep_gemm/include').rglob('*.hpp')}
assert headers==manifest['headers'] and len(headers)==49
sdk=Path('/usr/local/Ascend/cann-9.3.0');tmp=r/'tmp';tmp.mkdir(exist_ok=True)
env=dict(os.environ,LD_LIBRARY_PATH=str(runtime/'compiler-runtime')+':'+str(sdk/'lib64')+':'+os.environ.get('LD_LIBRARY_PATH',''),
         PYTHONPATH=str(runtime/'source')+':'+str(runtime/'source/tests')+':'+os.environ.get('PYTHONPATH',''),
         PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',TMPDIR=str(tmp),OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')
code="import hashlib,json,pathlib,torch,torch_npu,deep_gemm; p=pathlib.Path(deep_gemm._C.__file__); print(json.dumps(dict(extension=str(p),extension_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),torch=torch.__version__,torch_npu=torch_npu.__version__)))"
p=subprocess.run(['/usr/local/python3.12.13/bin/python3','-c',code],capture_output=True,text=True,env=env,timeout=60,cwd=runtime/'source')
(r/'runtime-import.stdout').write_text(p.stdout);(r/'runtime-import.stderr').write_text(p.stderr)
assert p.returncode==0,'Runtime import failed; inspect saved stderr'
lines=[line for line in p.stdout.splitlines() if line.startswith('{')];assert lines
imported=json.loads(lines[-1]);assert imported['extension_sha256']==EXTENSION_SHA
result=dict(status='PASS',node=NODE,revision=REV,header_count=len(headers),headers=headers,
            verified_files=len(manifest['files']),repaired_path_count=len(repairs),repaired_paths=repairs,
            archive_sha256=PACKAGE_SHA,runtime=str(runtime),**imported)
(r/'runtime-ready.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''


def one(n):
    alias = "ep64-" + str(n)
    values = dict(REMOTE=REMOTE, REV=REV, NODE=n - 57, PACKAGE_SHA=PACKAGE_SHA, EXTENSION_SHA=EXTENSION_SHA)
    code = "\n".join(key + "=" + repr(value) for key, value in values.items()) + "\n" + CODE
    p = subprocess.run([SSH, "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", alias,
                        "docker exec deepep_test python3 -c " + shlex.quote(code)],
                       capture_output=True, timeout=100)
    (ROOT / (alias + "-runtime-repair.stdout")).write_bytes(p.stdout)
    (ROOT / (alias + "-runtime-repair.stderr")).write_bytes(p.stderr)
    assert p.returncode == 0, "Runtime recovery failed: " + alias + "; inspect saved output"
    lines = [line for line in p.stdout.decode("utf-8", errors="replace").splitlines() if line.startswith("{")]
    assert lines
    result = json.loads(lines[-1])
    canonical = json.loads((ROOT / "candidate-manifest-canonical.json").read_text())
    assert result["headers"] == canonical["headers"] and result["revision"] == canonical["revision"] == REV
    return result


with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    hosts = list(pool.map(one, range(57, 65)))
assert len(hosts) == 8 and all(row["status"] == "PASS" for row in hosts)
(ROOT / "runtime-deployment-verified.json").write_text(json.dumps(dict(revision=REV, hosts=hosts), indent=2), encoding="utf-8")
print(json.dumps(dict(status="PASS", revision=REV, hosts=[{key: value for key, value in row.items()
                 if key not in ("headers", "repaired_paths")} for row in hosts], npu_workload_started=False)))
