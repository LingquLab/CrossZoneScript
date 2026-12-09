"""Export validated source and SDK closure inside green for native Torch 2.12 builds."""
import hashlib,json,tarfile
from pathlib import Path
base=Path('/root/deepep-build-validation');root=base/'ep16-p2p3-native212-host184-export-v1'
assert not root.exists(),'Preserve existing source export'
root.mkdir();manifest=dict(source_host='90.90.93.81',runtimes={})
paths=[]
for label,name,rev in [('p2','ep16-wave-p2-clockv2-build-af83277-host81-v1','af8327766fe15646ecb4fbf169c40ed353d04b27'),('p3','ep16-wave-p3-clockv2-build-b9eaad1-host81-v1','b9eaad13e11e2f47f369e5e5ff8e216842ddd126')]:
 build=base/name;p=json.loads((build/'prepare-receipt.json').read_text());assert p['status']=='PREPARED' and p['revision']==rev
 paths.append((Path(p['runtimes']['wave']['source']),'sources/'+label));manifest['runtimes'][label]=p
 if label=='p3':sdk=Path(p['sdk']);manifest['config']=json.loads((build/'config.json').read_text())
assert hashlib.sha256((sdk/'lib/libshmem.so').read_bytes()).hexdigest()=='8c703e123bf3981836ee067d598a0957acca8a8d00e8ef7ef8783f08b5516cb8'
paths.append((sdk,'sdk'));file=root/'source-manifest.json';file.write_text(json.dumps(manifest,indent=2));paths.append((file,'source-manifest.json'))
def keep(m):
 parts=Path(m.name).parts
 if any(x in ['.git','build','dist','__pycache__','.pytest_cache'] or x.endswith('.egg-info') for x in parts):return None
 assert m.isdir() or m.isfile(),'Unsupported source archive member'
 return m
archive=root/'sources.tar.gz'
with tarfile.open(archive,'w:gz',dereference=True) as t:
 for source,name in paths:t.add(source,arcname=name,filter=keep)
assert archive.stat().st_size<=1024*1024*1024
print(json.dumps(dict(status='PREPARED',device_launch=False,archive=str(archive),bytes=archive.stat().st_size,sha256=hashlib.sha256(archive.read_bytes()).hexdigest()),separators=(',',':')))
