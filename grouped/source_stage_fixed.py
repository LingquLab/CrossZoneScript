# Copyright (c) 2026 TileXR Project.
# 从固定 Git SHA 准备代码与依赖归档；不连接 NPU，不执行产品。
from pathlib import Path
import subprocess,json,tarfile,hashlib,io,sys,time
root=Path.cwd()/'sources-v2'; root.mkdir(exist_ok=True)
repo_url='https://github.com/LingquLab/TileXR.git'
versions={'baseline-fixed':'47b490ad5f407fa1ab0d8096593570a584b89b9b','candidate-fixed':'970fc23d12821152f7b31baf8bf3994be5bb769a'}
deps={'3rdparty/picojson':'25fc213cca61ea22b3c2e4db8def9927562ba5f7','3rdparty/spdlog':'d5275e3343c4dca4feb9fa772199181509f2a657'}
rows=[]
for name,revision in versions.items():
 src=root/name; src.mkdir(exist_ok=True)
 log=root/(name+'-git.log')
 def run(args,timeout=180):
  with log.open('ab') as out:
   p=subprocess.run(args,cwd=src,stdout=out,stderr=out,timeout=timeout)
  if p.returncode: raise RuntimeError('Git stage failed for '+name+'; local log '+str(log))
 if not (src/'.git').exists():
  run(['git','init']);run(['git','remote','add','origin',repo_url])
 run(['git','fetch','--depth=1','origin',revision])
 run(['git','checkout','--detach',revision])
 assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=src,text=True).strip()==revision
 run(['git','submodule','update','--init','--depth=1',*deps],timeout=240)
 for dep,sha in deps.items():
  actual=subprocess.check_output(['git','-C',str(src/dep),'rev-parse','HEAD'],text=True).strip()
  assert actual==sha,(dep,actual)
 assert not subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=src,text=True).strip()
 package=root/(name+'.tgz'); hashes={}
 with tarfile.open(package,'w:gz') as dst:
  for sub,sha,prefix in [('',revision,'source/'),*[(dep,sha,'source/'+dep+'/') for dep,sha in deps.items()]]:
   data=subprocess.check_output(['git','-C',str(src/sub),'archive','--format=tar','--prefix='+prefix,sha])
   with tarfile.open(fileobj=io.BytesIO(data),mode='r:') as archive:
    for member in archive:
     stream=archive.extractfile(member) if member.isfile() else None
     payload=stream.read() if stream else None
     if member.isfile():hashes[member.name]=hashlib.sha256(payload).hexdigest()
     dst.addfile(member,io.BytesIO(payload) if payload is not None else None)
  identity=json.dumps({'repository':repo_url,'revision':revision,'dependencies':deps,'sha256':hashes},sort_keys=True).encode()
  info=tarfile.TarInfo('source-identity.json');info.size=len(identity);dst.addfile(info,io.BytesIO(identity))
 rows.append({'name':name,'revision':revision,'files':len(hashes),'package':str(package),'bytes':package.stat().st_size,'sha256':hashlib.sha256(package.read_bytes()).hexdigest()})
print(json.dumps(rows))
