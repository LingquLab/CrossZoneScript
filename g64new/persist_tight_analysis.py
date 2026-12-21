"""Persist completed CPU analysis only; no NPU calls or library changes."""
from connection import *
import hashlib,io,tarfile
location=json.loads((evidence/'profile-location-tight.json').read_text());root=Path(location['root'])
index=json.loads((evidence/'tight-skew-input-index.json').read_text());assert len(index)==4
assert {x['schedule_iteration'] for x in index}==set(range(4))
selected={}
for item in index:
 cap=Path(item['cap']);assert cap.is_relative_to(root)
 for name in ['merged-manifest.json','tight-physical-analysis.json','skew-input.txt','tight-skew683.csv','tight-skew683-summary.json']:
  path=cap/name;assert path.is_file();selected[str(path.relative_to(root))]=path
 full=json.loads((cap/'tight-physical-analysis.json').read_text());report=Path(full['summary']['report'])
 assert report.is_relative_to(root)
 for path in report.rglob('*'):
  if path.is_file():selected[str(path.relative_to(root))]=path
 cross=cap.parent.parent/'tight-cross-round.json';assert cross.is_file();selected[str(cross.relative_to(root))]=cross
for name in ['tight-summary.json']:
 path=root/name;assert path.is_file();selected[name]=path
package=io.BytesIO();manifest=[]
with tarfile.open(fileobj=package,mode='w:gz') as archive:
 for name,path in sorted(selected.items()):
  assert not Path(name).is_absolute() and '..' not in Path(name).parts
  archive.add(path,arcname=name);manifest.append(dict(path=name,bytes=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
target=shared+'/summary/'+args['labels'][0]+'-analysis'
p=cloud(0,'test ! -e '+target+' && mkdir -p '+target+' && tar xzf - -C '+target,package.getvalue(),timeout=240)
assert p.returncode==0,'analysis persistence failed; inspect saved state before any repeat'
payload=json.dumps(dict(target=target,files=manifest),indent=2)
p=cloud(0,'cat > '+target+'/analysis-files.json',payload.encode());assert p.returncode==0
(evidence/'tight-analysis-files.json').write_text(payload)
print(json.dumps(dict(label=args['labels'][0],shared_analysis=target,artifact_files=len(manifest),scope='Completed SDK08 and pinned C++ CPU analysis persisted with hashes. Original records remain unchanged; no new NPU measurement or performance claim.')),flush=True)
