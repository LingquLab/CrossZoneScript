from datetime import datetime,timezone
from pathlib import Path
import hashlib,io,json,tarfile
from transport import WORK,run
REPO='https://github.com/SilentEmotion/DeepGEMM-Ascend-private.git'
SUBMODULES={'third-party/deep-jit':'https://github.com/deepseek-ai/DeepJIT.git','third-party/magic_enum':'https://github.com/Neargye/magic_enum.git'}

def fetch(repo,url,commit,ref):
 if not (repo/'HEAD').is_file():run(['git','init','--bare',str(repo)])
 run(['git','-C',str(repo),'fetch','--depth=1','--no-tags',url,commit+':'+ref],180)
 assert run(['git','-C',str(repo),'rev-parse',ref],text=True).strip()==commit

def source_archive(name,commit):
 cache=Path('D:/7_server_check/crose-zone/podc-branch-compare-948612e9');cache.mkdir(parents=True,exist_ok=True);repo=cache/'source.git';fetch(repo,REPO,commit,'refs/candidates/'+name+'-'+commit)
 streams=[run(['git','-C',str(repo),'archive','--format=tar',commit],100)]
 pins={}
 for path,url in SUBMODULES.items():
  pin=run(['git','-C',str(repo),'rev-parse',commit+':'+path],text=True).strip();pins[path]=pin
  sub=cache/(Path(path).name+'.git');fetch(sub,url,pin,'refs/candidates/pinned-'+pin)
  streams.append(run(['git','-C',str(sub),'archive','--format=tar','--prefix='+path+'/',pin,'include'],100))
 target=WORK/(name+'-source.tar.gz');digests={}
 with tarfile.open(target,'w:gz') as out:
  for data in streams:
   with tarfile.open(fileobj=io.BytesIO(data)) as archive:
    for member in archive:
     content=archive.extractfile(member).read() if member.isfile() else None
     if content is not None:digests[member.name]=hashlib.sha256(content).hexdigest()
     out.addfile(member,io.BytesIO(content) if content is not None else None)
  manifest=json.dumps(dict(commit=commit,submodules=pins,files=digests,source_modified=False,source_patch=None),indent=2).encode()
  info=tarfile.TarInfo('source-manifest.json');info.size=len(manifest);out.addfile(info,io.BytesIO(manifest))
 return target
