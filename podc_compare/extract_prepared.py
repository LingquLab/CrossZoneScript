"""Extract only the hash-verified task archives and their CANN guard symlinks."""
import json,tarfile
from pathlib import Path
ROOT=Path(__file__).parent
CANN='/usr/local/Ascend/cann-9.3.0.P257'

def main():
 for branch in ['m256','m128']:
  with tarfile.open(ROOT/(branch+'-prepared.tar.gz')) as archive:
   for member in archive.getmembers():
    p=Path(member.name)
    assert not p.is_absolute() and '..' not in p.parts and p.parts[0]==branch
    if member.issym():assert member.linkname.startswith(CANN+'/')
    assert not member.islnk()
   archive.extractall(ROOT,filter='fully_trusted')
 print(json.dumps(dict(pass_=True)))

if __name__=='__main__':main()
