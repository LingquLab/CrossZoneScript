"""Distribute the freshly rebuilt integration package and verify every runtime file; CPU only."""
import argparse,hashlib,json,shlex
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from control import Control,HOSTS,ROOT,RUNC
from control_common import COMPATIBILITY
COMMIT='f14e5a51c58805e8cc6af0d3cf2cc99847a5e5bc'
HEADER='62251001b3d1981440be688a09ec0e073af8c3260dabf4cbd540645fcde17e79'
EXTENSION='64d401bc786698522df81f6ecb95d21eae98daa87c9bec6f42da906233349f73'
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);args=json.loads(p.parse_args().args_file.read_text());assert args=={'commit':COMMIT}
 control=Control()
 pack=r'''
import hashlib,json,sys,tarfile
from pathlib import Path
r=Path(ROOT);result=json.loads((r/'build/result.json').read_text());assert result['status']=='PASS' and result['commit']==COMMIT
assert result['headers_sha256']==HEADER and result['host_extension_sha256']==EXTENSION
compat=r/'host-compatibility.json';data=COMPATIBILITY_JSON.encode()
if compat.exists():assert compat.read_bytes()==data
else:compat.write_bytes(data)
old=Path('/tmp/pr3-recvbench-20261217-ep64-r8/build')
for name in ('read-policy-probe.json','readiness-probe/run-result.json'):
 p=r/'build'/name;p.parent.mkdir(parents=True,exist_ok=True);raw=(old/name).read_bytes()
 if p.exists():assert p.read_bytes()==raw
 else:p.write_bytes(raw)
names=['host-compatibility.json','build/result.json','build/read-policy-probe.json','build/readiness-probe/run-result.json','candidate/csrc/apis/aclnn.hpp']
for rel in ('deep_gemm','tests'):
 names.extend(str(p.relative_to(r)) for p in sorted((r/'candidate'/rel).rglob('*')) if p.is_file() and '__pycache__' not in p.parts and not p.name.endswith('.pyc'))
assert all(not (r/n).is_symlink() for n in names)
manifest=[dict(path=n,bytes=(r/n).stat().st_size,sha256=hashlib.sha256((r/n).read_bytes()).hexdigest()) for n in sorted(names)]
m=r/'build/distribution-manifest.json';raw=json.dumps(manifest,indent=2).encode()
if m.exists():assert m.read_bytes()==raw
else:m.write_bytes(raw)
archive=r/'build/runtime.tar.gz'
if not archive.exists():
 with tarfile.open(archive,'w:gz') as t:
  for name in (*sorted(names),'build/distribution-manifest.json'):t.add(r/name,arcname=name,recursive=False)
assert archive.stat().st_size<150*1024*1024
sys.stdout.buffer.write(archive.read_bytes())
'''.replace('COMPATIBILITY_JSON',repr(json.dumps(COMPATIBILITY,indent=2))).replace('ROOT',repr(ROOT)).replace('COMMIT',repr(COMMIT)).replace('HEADER',repr(HEADER)).replace('EXTENSION',repr(EXTENSION))
 row=control.call('ep64-63',RUNC+shlex.quote(pack),label='runtime-pack',timeout=180)
 assert row['ssh_exit']==0,'Runtime archive preparation failed; inspect saved local diagnostics'
 payload=(control.directory/'runtime-pack-ep64-63.stdout').read_bytes();assert 0<len(payload)<150*1024*1024
 archive_sha=hashlib.sha256(payload).hexdigest()
 deploy=r'''
import hashlib,io,json,sys,tarfile
from pathlib import Path
r=Path(ROOT);raw=sys.stdin.buffer.read();assert hashlib.sha256(raw).hexdigest()==ARCHIVE_SHA
r.mkdir(exist_ok=True)
with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as t:
 members=t.getmembers();assert all(m.isfile() and not Path(m.name).is_absolute() and '..' not in Path(m.name).parts for m in members)
 manifest=json.load(t.extractfile('build/distribution-manifest.json'));assert len({m.name for m in members})==len(manifest)+1
 for m in members:
  p=r/m.name;data=t.extractfile(m).read();p.parent.mkdir(parents=True,exist_ok=True)
  if p.exists():assert p.is_file() and p.read_bytes()==data,('Existing file differs',m.name)
  else:p.write_bytes(data)
for item in manifest:
 p=r/item['path'];assert p.stat().st_size==item['bytes'] and hashlib.sha256(p.read_bytes()).hexdigest()==item['sha256']
result=json.loads((r/'build/result.json').read_text());assert result['commit']==COMMIT and result['status']=='PASS'
assert result['headers_sha256']==HEADER and result['host_extension_sha256']==EXTENSION
include=r/'candidate/deep_gemm/include';h=hashlib.sha256()
for p in sorted(include.rglob('*.hpp')):h.update(p.relative_to(include).as_posix().encode()+bytes([0]));h.update(p.read_bytes())
assert h.hexdigest()==HEADER
assert hashlib.sha256((r/'candidate/deep_gemm/_C.cpython-312-aarch64-linux-gnu.so').read_bytes()).hexdigest()==EXTENSION
old=Path('/tmp/codex-pr3-fw1-d7a9c0e-ep64-bs256-t1-20261216')
assert hashlib.sha256((old/'sdk-install/lib64/libtile-comm.so').read_bytes()).hexdigest()==result['sdk_sha256']=='db6868e1f9d393c4240d7d74ccb76ec08dd2ca822780120640873381c1158a88'
proof=json.loads((r/'build/read-policy-probe.json').read_text());assert proof['commit']=='0d6a3da5497d6090e32cad34795255a4de16cd3c'
assert all(p['failures']==0 and p['published_round']==32 for p in proof['configurations'] if p['load_policy'] in (1,2))
report=dict(status='PASS',commit=COMMIT,archive_sha256=ARCHIVE_SHA,verified_files=len(manifest),headers_sha256=HEADER,extension_sha256=EXTENSION,npu_workload_started=False)
(r/'build/runtime-distributed.json').write_text(json.dumps(report,indent=2));print(json.dumps(report))
'''.replace('ROOT',repr(ROOT)).replace('ARCHIVE_SHA',repr(archive_sha)).replace('COMMIT',repr(COMMIT)).replace('HEADER',repr(HEADER)).replace('EXTENSION',repr(EXTENSION))
 with ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(lambda host:control.call(host,RUNC+shlex.quote(deploy),payload=payload,label='runtime-distribute',timeout=240),HOSTS))
 assert all(row['ssh_exit']==0 and row.get('result') and row['result'].get('status')=='PASS' for row in rows),rows
 report=dict(status='PASS',commit=COMMIT,archive_sha256=archive_sha,archive_bytes=len(payload),hosts=rows,npu_workload_started=False)
 (control.directory/'runtime-distribution.json').write_text(json.dumps(report,indent=2))
 control.prepare()
 print(json.dumps(report))
if __name__=='__main__':main()
