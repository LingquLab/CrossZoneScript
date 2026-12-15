"""Copy existing timer JSONs to the user-authorized Windows report directory."""
import concurrent.futures,hashlib,json,os,shlex,shutil,subprocess,tarfile
from pathlib import Path
REV='9c124044f70771a50bcc3ac1f5bc7464e34535dd'
RUN='/dev/shm/codex-megamoe-ep64-countmetaphase-bs256-alignedtimer02'
DEST=Path(r'C:\Users\l00654177\Desktop\URMA技术报告\megamoe')/'ep64_bs256_9c12404_metadata_phases_retry02'
STATE=Path.cwd()/'countmetaphase-alignedtimer02-download';STATE.mkdir(exist_ok=True)
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe';SSH=str(native) if native.is_file() else shutil.which('ssh')
def argv(n,code):
 code='RUN='+repr(RUN)+'\nREV='+repr(REV)+'\nNODE='+str(n-57)+'\n'+code
 return [SSH,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=15','ep64-'+str(n),'docker exec deepep_test python3 -c '+shlex.quote(code)]
PROBE=r'''
import hashlib,json
from pathlib import Path
r=Path(RUN)/'results';rows=[]
for rank in range(NODE*8,(NODE+1)*8):
 d=r/f'rank{rank:04d}';assert json.loads((d/'metadata.json').read_text())['revision']==REV
 for sample in range(3):
  p=d/f'native-timer-{sample:02d}'/f'rank{rank:04d}_metadata_phases.json'
  assert p.is_file() and not p.is_symlink()
  h=hashlib.sha256()
  with p.open('rb') as f:
   while b:=f.read(1024*1024):h.update(b)
  rows.append(dict(rank=rank,sample=sample,path=f'native-timer-{sample:02d}/'+p.name,bytes=p.stat().st_size,sha256=h.hexdigest()))
print(json.dumps(rows))
'''
STREAM=r'''
import sys,tarfile
from pathlib import Path
r=Path(RUN)/'results'
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',format=tarfile.GNU_FORMAT) as out:
 for rank in range(NODE*8,(NODE+1)*8):
  for sample in range(3):
   p=r/f'rank{rank:04d}'/f'native-timer-{sample:02d}'/f'rank{rank:04d}_metadata_phases.json'
   assert p.is_file() and not p.is_symlink()
   out.add(p,arcname=f'native-timer-{sample:02d}/'+p.name,recursive=False)
'''
def probe(n):
 p=subprocess.run(argv(n,PROBE),capture_output=True,timeout=180)
 (STATE/f'{n}-probe.stderr').write_bytes(p.stderr);assert p.returncode==0,'Source probe failed '+str(n)
 rows=json.loads(p.stdout.decode());assert len(rows)==24
 return n,rows
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:sources=dict(pool.map(probe,range(57,65)))
files=[dict(host='ep64-'+str(n),**row) for n,rows in sources.items() for row in rows]
assert len(files)==192 and len({r['path'] for r in files})==192
DEST.mkdir(parents=True,exist_ok=True)
assert shutil.disk_usage(DEST).free>sum(r['bytes'] for r in files)*2+512*1024**2,'Insufficient destination disk space'
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  while b:=f.read(1024*1024):h.update(b)
 return h.hexdigest()
def download(n):
 expected={r['path']:r for r in sources[n]}
 if all((DEST/name).is_file() and digest(DEST/name)==r['sha256'] for name,r in expected.items()):return dict(host='ep64-'+str(n),files=24,reused=True)
 archive=STATE/f'ep64-{n}.tar.gz.partial'
 with archive.open('wb') as out,(STATE/f'{n}-transfer.stderr').open('wb') as err:
  p=subprocess.run(argv(n,STREAM),stdout=out,stderr=err,timeout=900)
 assert p.returncode==0,'Transfer failed '+str(n)
 seen=set()
 with tarfile.open(archive,'r:gz') as t:
  for m in t:
   assert m.isfile() and m.name in expected and m.name not in seen
   seen.add(m.name);r=expected[m.name];assert m.size==r['bytes']
   dst=DEST/m.name;dst.parent.mkdir(exist_ok=True)
   if dst.exists():assert dst.is_file() and digest(dst)==r['sha256'],'Existing different file '+m.name;continue
   part=dst.with_suffix('.json.partial')
   with part.open('wb') as out:shutil.copyfileobj(t.extractfile(m),out)
   assert digest(part)==r['sha256'],'Hash mismatch '+m.name
   with part.open(encoding='utf-8') as f:data=json.load(f)
   assert isinstance(data.get('cores'),list),'Invalid trace '+m.name
   del data
   part.rename(dst)
 assert seen==set(expected)
 archive.rename(archive.with_suffix(''))
 return dict(host='ep64-'+str(n),files=24,reused=False)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:hosts=list(pool.map(download,range(57,65)))
for r in files:
 p=DEST/r['path'];assert p.stat().st_size==r['bytes'] and digest(p)==r['sha256']
manifest=dict(revision=REV,world_size=64,bs_per_rank=256,timer_samples_per_rank=3,source_run=RUN,files=files)
(DEST/'phase-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
(DEST/'PHASE_SHA256SUMS').write_text(''.join(r['sha256']+'  '+r['path']+'\n' for r in sorted(files,key=lambda x:x['path'])),encoding='utf-8')
report=dict(status='PASS',destination=str(DEST),json_phase_files=192,rounds=3,ranks=64,total_bytes=sum(r['bytes'] for r in files),all_sha256_verified=True,manifest_sha256=digest(DEST/'phase-manifest.json'),hosts=hosts,npu_workload_started=False)
(STATE/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False))
