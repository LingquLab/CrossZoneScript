"""Distribute verified receive variants; never start NPU work."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shlex
from control import Control, HOSTS, ROOT, RUNC, fail


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args == {'commit': '64968df49582cbf2941121a5660bd6f46627250a'}
    control = Control()
    pack = r'''
import hashlib,json,sys,tarfile
from pathlib import Path
r=Path(ROOT_PATH)
result=json.loads((r/'build/result.json').read_text());assert result['status']=='PASS' and result['commit']==COMMIT
probe=json.loads((r/'build/readiness-probe/run-result.json').read_text());assert probe['status']=='PASS' and probe['fixed_epoch_rows']==[7,7]
names=['build/result.json','build/source-ready.json','build/template.json','build/readiness-probe/run-result.json','build/read-policy-probe.json']
for variant in ('candidate','baseline'):
 for rel in ('deep_gemm','tests'):
  names.extend(str(p.relative_to(r)) for p in sorted((r/variant/rel).rglob('*')) if p.is_file())
 names.extend([variant+'/csrc/apis/aclnn.hpp','build/'+variant+'/kernel.o'])
assert all(not (r/n).is_symlink() for n in names)
manifest=[{'path':n,'sha256':hashlib.sha256((r/n).read_bytes()).hexdigest(),'bytes':(r/n).stat().st_size} for n in sorted(names)]
m=r/'build/distribution-manifest.json';raw=json.dumps(manifest,indent=2).encode()
if m.exists():assert m.read_bytes()==raw
else:m.write_bytes(raw)
archive=r/'build/runtime.tar.gz'
if not archive.exists():
 with tarfile.open(archive,'w:gz') as t:
  for name in (*sorted(names),'build/distribution-manifest.json'):t.add(r/name,arcname=name,recursive=False)
assert archive.stat().st_size<50*1024*1024
sys.stdout.buffer.write(archive.read_bytes())
'''.replace('ROOT_PATH', repr(ROOT)).replace('COMMIT', repr(args['commit']))
    row = control.call('ep64-63', RUNC + shlex.quote(pack), label='runtime-pack', timeout=120)
    assert row['ssh_exit'] == 0, 'Archive creation failed; read saved runtime-pack diagnostics'
    payload = (control.directory / 'runtime-pack-ep64-63.stdout').read_bytes()
    assert 0 < len(payload) < 50 * 1024 * 1024
    archive_sha = hashlib.sha256(payload).hexdigest()
    deploy = r'''
import hashlib,io,json,sys,tarfile
from pathlib import Path
r=Path(ROOT_PATH);raw=sys.stdin.buffer.read();assert hashlib.sha256(raw).hexdigest()==ARCHIVE_SHA
r.mkdir(exist_ok=True)
with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as t:
 members=t.getmembers()
 assert all(m.isfile() and not Path(m.name).is_absolute() and '..' not in Path(m.name).parts for m in members)
 manifest=json.load(t.extractfile('build/distribution-manifest.json'))
 assert len({m.name for m in members})==len(manifest)+1
 for m in members:
  p=r/m.name;data=t.extractfile(m).read();p.parent.mkdir(parents=True,exist_ok=True)
  if p.exists():assert p.is_file() and p.read_bytes()==data,('Existing file differs',m.name)
  else:p.write_bytes(data)
for entry in manifest:
 p=r/entry['path'];assert p.stat().st_size==entry['bytes'] and hashlib.sha256(p.read_bytes()).hexdigest()==entry['sha256']
expected={'candidate':'a0862abda19dc9157aecfafdcb8bea32770964f5d320f491b025fd80c2947bc2','baseline':'f6f789f6f9341c4b5d53febd78cb447d1de7111925d25fd539a5a8e18b9c45ca'}
for variant in expected:
 include=r/variant/'deep_gemm/include';files=sorted(include.rglob('*.hpp'));assert len(files)==60
 h=hashlib.sha256()
 for p in files:h.update(p.relative_to(include).as_posix().encode()+bytes([0]));h.update(p.read_bytes())
 assert h.hexdigest()==expected[variant]
 assert hashlib.sha256((r/variant/'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so').read_bytes()).hexdigest()=='f3b1e5a82ee643f5f55179637e541e20634ad3f4e37fa030053f1ca11ce86d5d'
legacy=Path('/tmp/codex-pr3-fw1-d7a9c0e-ep64-bs256-t1-20261216')
sdk=legacy/'sdk-install/lib64/libtile-comm.so'
assert hashlib.sha256(sdk.read_bytes()).hexdigest()=='db6868e1f9d393c4240d7d74ccb76ec08dd2ca822780120640873381c1158a88'
assert (legacy/'TileXR/include').is_dir() and (legacy/'env.sh').is_file()
for name in ('tmp','torch-extensions','jit/candidate','jit/baseline'):(r/name).mkdir(parents=True,exist_ok=True)
result={'status':'PASS','commit':COMMIT,'archive_sha256':ARCHIVE_SHA,'verified_files':len(manifest),'headers_sha256':expected,'npu_workload_started':False}
proof=json.loads((r/'build/read-policy-probe.json').read_text());assert proof['commit']=='0d6a3da5497d6090e32cad34795255a4de16cd3c'
assert all(x['failures']==0 and x['published_round']==32 for x in proof['configurations'] if x['load_policy'] in (1,2))
(r/'build/runtime-distributed.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''.replace('ROOT_PATH', repr(ROOT)).replace('ARCHIVE_SHA', repr(archive_sha)).replace('COMMIT', repr(args['commit']))
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(lambda host: control.call(host, RUNC + shlex.quote(deploy), payload=payload,
            label='runtime-distribute', timeout=180), HOSTS))
    success = all(row.get('ssh_exit') == 0 and row.get('result') and row['result'].get('status') == 'PASS'
        for row in rows)
    report = dict(status='PASS' if success else 'FAIL', commit=args['commit'], archive_sha256=archive_sha,
        archive_bytes=len(payload), hosts=rows, npu_workload_started=False)
    (control.directory / 'runtime-distribution.json').write_text(json.dumps(report, indent=2))
    if not success:
        fail('runtime-distribution', rows)
    print(json.dumps(report))


if __name__ == '__main__':
    main()
