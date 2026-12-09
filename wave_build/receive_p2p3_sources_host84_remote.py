"""Receive a source/SDK archive into one new private validation root."""
import hashlib,json,sys,tarfile
from pathlib import Path
root=Path(ROOT);assert not root.exists()
root.mkdir(parents=True);archive=root/'sources.tar.gz'
with archive.open('wb') as f:
 total=0
 while True:
  chunk=sys.stdin.buffer.read(1024*1024)
  if not chunk:break
  total+=len(chunk);assert total<=1024*1024*1024;f.write(chunk)
assert total==ARCHIVE_BYTES and hashlib.sha256(archive.read_bytes()).hexdigest()==ARCHIVE_SHA
with tarfile.open(archive,'r:gz') as t:
 members=t.getmembers();assert sum(m.size for m in members)<=5*1024*1024*1024
 for m in members:
  target=(root/m.name).resolve();assert target.is_relative_to(root)
  if m.isdir():target.mkdir(parents=True,exist_ok=True);continue
  assert m.isfile();target.parent.mkdir(parents=True,exist_ok=True)
  with t.extractfile(m) as source,target.open('wb') as dest:
   while True:
    data=source.read(1024*1024)
    if not data:break
    dest.write(data)
  target.chmod(m.mode&0o777)
manifest=json.loads((root/'source-manifest.json').read_text())
sdk=root/'sdk';assert hashlib.sha256((sdk/'lib/libshmem.so').read_bytes()).hexdigest()=='8c703e123bf3981836ee067d598a0957acca8a8d00e8ef7ef8783f08b5516cb8'
for label,prior in manifest['runtimes'].items():
 donor=root/'donor'/label;donor.mkdir(parents=True)
 prior.update(root=str(donor),host='90.90.93.84',sdk=str(sdk))
 prior['runtimes']['wave']['source']=str(root/'sources'/label)
 prior['runtimes']['wave']['python']='/root/miniforge3/envs/py311_luya/bin/python'
 (donor/'prepare-receipt.json').write_text(json.dumps(prior,indent=2))
 cfg=manifest['config'];cfg.update(root=str(donor),host='90.90.93.84',cann='/usr/local/Ascend/cann-9.2.T101',python='/root/miniforge3/envs/py311_luya/bin/python',sdk=str(sdk),bs=256)
 (donor/'config.json').write_text(json.dumps(cfg,indent=2))
(root/'transfer-receipt.json').write_text(json.dumps(dict(status='PREPARED',device_launch=False,archive_sha256=ARCHIVE_SHA),indent=2))
print(json.dumps(dict(status='PREPARED',device_launch=False,root=str(root)),separators=(',',':')))
