"""Package only installed pure-Python pytest dependencies for a private .188 runtime."""
import hashlib,importlib.metadata as md,json,tarfile
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-gate0-host188-pytest-export-v1');assert not root.exists();root.mkdir()
versions={};files=[]
for name in ['pytest','iniconfig','packaging','pluggy','pygments']:
 d=md.distribution(name);versions[name]=d.version;site=Path(d.locate_file('')).resolve()
 for relative in d.files or []:
  p=Path(d.locate_file(relative)).resolve()
  if not p.is_file() or not p.is_relative_to(site) or '__pycache__' in p.parts:continue
  assert p.suffix not in ('.so','.dll','.pyd'),'Expected pure-Python test dependencies'
  files.append((p,p.relative_to(site).as_posix()))
manifest=root/'pytest-manifest.json';manifest.write_text(json.dumps(dict(versions=versions),indent=2))
archive=root/'pytest-deps.tar.gz'
with tarfile.open(archive,'w:gz') as t:
 for p,name in files:t.add(p,arcname='pytest-deps/'+name,recursive=False)
 t.add(manifest,arcname='pytest-manifest.json',recursive=False)
assert archive.stat().st_size<32*1024*1024
print(json.dumps(dict(status='PREPARED',device_launch=False,archive=str(archive),bytes=archive.stat().st_size,sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),versions=versions),separators=(',',':')))
