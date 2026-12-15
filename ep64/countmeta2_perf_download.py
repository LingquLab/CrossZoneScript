"""Preserve completed raw profiler evidence in the authorized green report directory."""
import concurrent.futures,hashlib,json,os,shlex,shutil,subprocess,tarfile
from pathlib import Path
REV='1c75d3dd434510aba0485ddefbd0690669162f96'
RUN='/dev/shm/codex-megamoe-ep64-countmeta2-bs256-perf01'
STATE=Path.cwd()/'countmeta2-perf01'
DEST=Path(r'C:\Users\l00654177\Desktop\URMA技术报告\megamoe')/'ep64_bs256_1c75d3d_countmeta2_write'
assert json.loads((STATE/'result.json').read_text())['status']=='PASS'
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe';SSH=str(native) if native.is_file() else shutil.which('ssh')
def argv(n,body):
 code='RUN='+repr(RUN)+'\nREV='+repr(REV)+'\nNODE='+str(n-57)+'\n'+body
 return [SSH,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=15','ep64-'+str(n),'docker exec deepep_test python3 -c '+shlex.quote(code)]
SELECT=r'''
from pathlib import Path
import hashlib,json
files=[]
for rank in range(NODE*8,(NODE+1)*8):
 d=Path(RUN)/'results'/f'rank{rank:04d}'
 assert json.loads((d/'metadata.json').read_text())['revision']==REV
 csvs=list(d.rglob('kernel_details*.csv'));assert len(csvs)==1
 paths=[(csvs[0],'kernel_details.csv'),(csvs[0].with_name('trace_view.json'),'trace_view.json')]+[(d/name,name) for name in ('metadata.json','correctness.json','clock_alignment.json','clock_validation.json')]
 for p,name in paths:
  assert p.is_file() and not p.is_symlink()
  files.append(dict(rank=rank,source=str(p),path=f'raw-profiler/rank{rank:04d}/'+name,bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
'''
PROBE=SELECT+'\nprint(json.dumps(files))\n'
STREAM=SELECT+'''
import sys,tarfile
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',format=tarfile.GNU_FORMAT) as archive:
 for row in files:archive.add(row['source'],arcname=row['path'],recursive=False)
'''
def probe(n):
 p=subprocess.run(argv(n,PROBE),capture_output=True,timeout=180);(STATE/f'raw-{n}-probe.stderr').write_bytes(p.stderr);assert p.returncode==0
 rows=json.loads(p.stdout.decode());assert len(rows)==48;return n,rows
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:sources=dict(pool.map(probe,range(57,65)))
rows=[x for host in sources.values() for x in host];assert len(rows)==384 and len({x['path'] for x in rows})==384
DEST.mkdir(parents=True,exist_ok=True);assert shutil.disk_usage(DEST).free>sum(x['bytes'] for x in rows)*2+512*1024**2
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def transfer(n):
 expected={x['path']:x for x in sources[n]}
 if all((DEST/name).is_file() and digest(DEST/name)==r['sha256'] for name,r in expected.items()):return dict(host=n,reused=True)
 archive=STATE/f'raw-{n}.tar.gz.partial'
 with archive.open('wb') as out,(STATE/f'raw-{n}-transfer.stderr').open('wb') as err:p=subprocess.run(argv(n,STREAM),stdout=out,stderr=err,timeout=900)
 assert p.returncode==0;seen=set()
 with tarfile.open(archive,'r:gz') as bundle:
  for m in bundle:
   assert m.isfile() and m.name in expected and m.name not in seen;seen.add(m.name);r=expected[m.name];assert m.size==r['bytes']
   dst=DEST/m.name;dst.parent.mkdir(parents=True,exist_ok=True)
   if dst.exists():assert dst.is_file() and digest(dst)==r['sha256'];continue
   partial=dst.with_suffix(dst.suffix+'.partial')
   with partial.open('wb') as out:shutil.copyfileobj(bundle.extractfile(m),out)
   assert digest(partial)==r['sha256'];partial.rename(dst)
 assert seen==set(expected);archive.rename(archive.with_suffix(''));return dict(host=n,reused=False)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:hosts=list(pool.map(transfer,range(57,65)))
assert all((DEST/r['path']).stat().st_size==r['bytes'] and digest(DEST/r['path'])==r['sha256'] for r in rows)
manifest=dict(revision=REV,source_run=RUN,files=rows)
(DEST/'profiler-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
report=dict(status='PASS',destination=str(DEST),files=len(rows),ranks=64,all_sha256_verified=True,manifest_sha256=digest(DEST/'profiler-manifest.json'),total_bytes=sum(r['bytes'] for r in rows),hosts=hosts,npu_workload_started=False)
(STATE/'raw-download.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False))
