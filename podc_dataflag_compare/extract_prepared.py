"""Validate task archive paths and allow only existing CANN guard symlinks."""
from pathlib import Path
import hashlib,json,tarfile,os
from constants import COMMITS,CANN
ROOT=Path(__file__).parent

def main():
 cfg=json.loads((ROOT/'deployment-input.json').read_text())
 for branch in COMMITS:
  if not cfg['builds'][branch].get('archive_sha256'):continue
  ready=ROOT/branch/'jit/prepared.json'
  if ready.is_file():
   current=json.loads(ready.read_text())
   if current['extension_sha256']==cfg['builds'][branch]['native_sha256']:continue
  p=ROOT/(branch+'-prepared.tar.gz');assert hashlib.sha256(p.read_bytes()).hexdigest()==cfg['builds'][branch]['archive_sha256']
  with tarfile.open(p) as archive:
   required=sum(m.size for m in archive.getmembers() if m.isfile())+256*1024*1024
   space=os.statvfs(ROOT);assert space.f_bavail*space.f_frsize>=required,'Insufficient original container storage for candidate extraction'
   for member in archive.getmembers():
    name=Path(member.name);assert not name.is_absolute() and '..' not in name.parts and name.parts[0]==branch and not member.islnk()
    if member.issym():assert member.linkname.startswith(CANN+'/')
   archive.extractall(ROOT,filter='fully_trusted')
 print(json.dumps(dict(pass_=True)))

if __name__=='__main__':main()
