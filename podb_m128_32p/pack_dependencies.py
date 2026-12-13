"""Copy existing public wheel files into a task-local dependency artifact; no installer."""
import hashlib,importlib.metadata,json,tarfile
from pathlib import Path
ROOT=Path(__file__).parent
NAMES=['tilelang','apache-tvm-ffi','torch-c-dlpack-ext','cloudpickle','ml-dtypes','numpy','psutil','tqdm','typing-extensions','z3-solver']

def main():
    records=[];files={};site=Path(importlib.metadata.distribution('tilelang').locate_file('')).resolve()
    assert importlib.metadata.version('tilelang')=='0.1.15' and importlib.metadata.version('apache-tvm-ffi')=='0.1.12'
    for name in NAMES:
        dist=importlib.metadata.distribution(name);records.append(dict(name=name,version=dist.version))
        assert Path(dist.locate_file('')).resolve()==site
        for entry in dist.files or []:
            source=Path(dist.locate_file(entry));rel=Path(str(entry))
            # Wheel console scripts are not needed for imports and lie outside site-packages.
            if rel.is_absolute() or '..' in rel.parts:continue
            if source.is_file():
                assert source.resolve().is_relative_to(site),'Dependency file escapes the existing installation'
                files[rel.as_posix()]=source
    assert files
    manifest=dict(distributions=records,source_python=__import__('sys').executable,source_site=str(site),files={name:hashlib.sha256(p.read_bytes()).hexdigest() for name,p in files.items()})
    path=ROOT/'dependency-manifest.json';path.write_text(json.dumps(manifest,indent=2))
    archive=ROOT/'dependencies-prepared.tar.gz'
    with tarfile.open(archive,'w:gz',compresslevel=2,dereference=True) as out:
        for name,p in sorted(files.items()):out.add(p,arcname='deps/'+name,recursive=False)
    result=dict(pass_=True,distributions=records,file_count=len(files),archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),archive_bytes=archive.stat().st_size,manifest_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),packages_installed=False,npu_initialized=False)
    (ROOT/'dependency-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
if __name__=='__main__':main()
