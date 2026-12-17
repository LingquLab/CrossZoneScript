"""Bundle the verified green source and runtime, excluding results and credentials."""
import hashlib
import io
import json
from pathlib import Path
import tarfile

BASE=Path('/home/cyj')
ROOT=BASE/'combine32-compare'
STAGE=ROOT/'pod3-migration1217'
IMAGE=Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/images/rootfs-verified32')
PIN='0d169414b9e080b3e9e487da66ee4caf33557dc7'
BENCH='a5efc765d518d3fabd74bf1219220f01e0453163e283404aaf76afdc144e1690'


def sha(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def files_in(source,relative,ancestors=()):
    actual=source.resolve(strict=True)
    assert actual not in ancestors,'SOURCE_SYMLINK_CYCLE'
    if source.is_dir():
        for child in sorted(source.iterdir()):
            if child.name in ('.git','__pycache__','build','jit') or child.suffix in ('.pyc','.o'):continue
            yield from files_in(child,relative/child.name,(*ancestors,actual))
    else:
        assert source.is_file(),'UNEXPECTED_SOURCE_FILE_TYPE'
        yield source,relative


def main():
    recipe=ROOT/'pushonlyabba1217/ep16/recipe'
    native=ROOT/'pushonly1217-tokenmajor'
    manifest=json.loads((native/'ep32-build-source.json').read_text())
    assert manifest['original_revision']==PIN and manifest['push_only_diagnostic']
    assert all(sha(native/name)==value for name,value in manifest['kernel_sha256'].items())
    assert sha(native/'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so')==manifest['reused_extension_sha256']
    assert sha(recipe/'abba_pushonly_bench.py')==BENCH
    assert sha(BASE/'verified32-sentinel/run-image.sh')=='8f319929a797e44a2dd14da1ef0bec9f1bcc756c0f5a5c73213b12ec57a06926'
    paths=['combine32-compare/pushonly1217-tokenmajor','combine32-compare/install',
        'combine32-compare/sentinel-tokenmajor1216-ep16-work/TileXR/include/tilexr',
        'combine32-compare/recipe/cleanup_image.py','combine32-compare/recipe/runtime_anchor.py',
        'verified32-sentinel/run-image.sh','verified32-sentinel/env.sh','verified32-sentinel/audit-bundle/config.json']
    for name in ('abba_pushonly_bench.py','abba_pushonly_common.py','abba_pushonly_run_case.sh',
            'run-env.sh','run-image-pushonly1217.sh','pushonly-expected1217.json',
            'phase-names-tokenmajor.json','benchmark-plan.json'):
        paths.append('combine32-compare/pushonlyabba1217/ep16/recipe/'+name)
    items=[item for relative in paths for item in files_in(BASE/relative,Path(relative))]
    assert len({str(relative) for _,relative in items})==len(items)<20000
    total=sum(source.stat().st_size for source,_ in items)
    assert total<512*1024**2,'UNEXPECTED_SOURCE_BUNDLE_SIZE'
    fingerprints={}
    for relative in ('usr/local/python3.12.16/bin/python3.12',
            'usr/local/python3.12.16/lib/python3.12/site-packages/torch/version.py',
            'usr/local/python3.12.16/lib/python3.12/site-packages/torch_npu/version.py','etc/os-release'):
        path=IMAGE/relative
        if path.is_file() and path.resolve().is_relative_to(IMAGE):fingerprints[relative]=sha(path)
    assert len(fingerprints)>=3,'IMAGE_IDENTITY_FILES_NOT_FOUND'
    information=dict(native_revision=PIN,benchmark_sha256=BENCH,files={str(relative):
        dict(sha256=sha(source),bytes=source.stat().st_size,mode=source.stat().st_mode&0o777)
        for source,relative in items},shared_image=str(IMAGE),image_identity_files=fingerprints,
        image_copy='Reuse the existing shared read-only image; no full local rootfs copy',total_file_bytes=total)
    encoded=(json.dumps(information,sort_keys=True,indent=2)+'\n').encode()
    STAGE.mkdir(exist_ok=True)
    archive=STAGE/'verified-abba-source.tar.gz'
    saved=STAGE/'bundle-receipt.json'
    if archive.exists():
        previous=json.loads(saved.read_text())
        assert sha(archive)==previous['sha256']
        with tarfile.open(archive,'r:gz') as tar:
            assert tar.extractfile('pod3-migration-manifest.json').read()==encoded,'SOURCE_CHANGED_SINCE_BUNDLE'
        print(json.dumps(previous,separators=(',',':')),flush=True)
        return 0
    temporary=archive.with_suffix('.gz.part')
    assert not temporary.exists(),'PARTIAL_SOURCE_BUNDLE_REQUIRES_INSPECTION'
    with tarfile.open(temporary,'x:gz',compresslevel=1,dereference=True) as tar:
        for source,relative in items:tar.add(source,arcname=str(relative),recursive=False)
        entry=tarfile.TarInfo('pod3-migration-manifest.json');entry.size=len(encoded);entry.mode=0o644
        tar.addfile(entry,io.BytesIO(encoded))
    temporary.rename(archive)
    receipt=dict(stage='POD3_SOURCE_BUNDLE_READY',archive=str(archive),sha256=sha(archive),
        bytes=archive.stat().st_size,files=len(items),expanded_bytes=total,native_revision=PIN,
        benchmark_sha256=BENCH,shared_image_identity_files=len(fingerprints),new_npu_tests=0)
    saved.write_text(json.dumps(receipt,indent=2))
    print(json.dumps(receipt,separators=(',',':')),flush=True)
    return 0


if __name__=='__main__':raise SystemExit(main())
