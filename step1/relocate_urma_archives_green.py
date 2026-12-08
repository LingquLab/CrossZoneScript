"""Move only this session's known result directories into the requested urma folder."""
import hashlib,json,os,shutil,time
from pathlib import Path
assert os.name=='nt'
base=Path('D:/work/UBX\u653b\u5173');dest=base/'urma';dest.mkdir(parents=True,exist_ok=True)
names=['2026-12-07-EP16-URMA-topology-0658a17','2026-12-07-EP16-alltoall-clock-b2fe7de','2026-12-08-EP16-rank0-fanout-86d7606','2026-12-08-EP16-rank0-token-bytes-2130f90-partial']
def digest(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for block in iter(lambda:f.read(1048576),b''):h.update(block)
 return h.hexdigest()
results=[]
for name in names:
 source=base/name;target=dest/name
 if not source.exists():
  results.append(dict(directory=str(target),status='ALREADY_IN_URMA' if target.is_dir() else 'NOT_PRESENT_YET'));continue
 assert source.is_dir()
 if target.exists():target=dest/(name+'-moved-'+str(time.time_ns()))
 archive=source/'archive.zip';oldhash=digest(archive) if archive.is_file() else None
 shutil.move(str(source),str(target))
 assert not source.exists() and target.is_dir()
 if oldhash:assert digest(target/'archive.zip')==oldhash
 manifest=target/'manifest.json'
 if manifest.is_file():
  for item in json.loads(manifest.read_text(encoding='utf-8'))['files']:
   assert digest(target/item['file'])==item['sha256']
 results.append(dict(directory=str(target),status='MOVED_AND_VERIFIED'))
print(json.dumps(dict(status='RELOCATED',parent=str(dest),directories=results,device_launch=False,test_reexecuted=False),ensure_ascii=True,separators=(',',':')))
