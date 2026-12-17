import glob, hashlib, json, os, shutil, subprocess, tarfile
from pathlib import Path

root=Path('/dev/shm/dispatch-full-babd8e0-9deb6eb9')
root.mkdir(exist_ok=True)
source=root/'src'
expected=os.environ['DISPATCH_SOURCE_SHA256']
archive=root/'source.tar'
assert hashlib.sha256(archive.read_bytes()).hexdigest()==expected,'Source upload hash mismatch'
identity=root/'source-sha256.txt'
if identity.exists():
    assert identity.read_text().strip()==expected,'Existing source directory belongs to another artifact'
else:
    assert not source.exists(),'Unidentified source directory already exists'
    source.mkdir()
    with tarfile.open(archive) as tar:tar.extractall(source,filter='data')
    identity.write_text(expected+'\n')

sdk=Path('/usr/local/Ascend/cann-9.3.0.P257')
compiler=sdk/'tools/hcc/bin/aarch64-target-linux-gnu-g++'
cxx=str(compiler) if compiler.is_file() else 'g++'
setup='source '+str(sdk/'set_env.sh')
build=root/'host-build.log'
if not (root/'host-build-pass.json').is_file():
    cmd=setup+' && export DG_USE_LOCAL_VERSION=0 MAX_JOBS=2 CXX='+cxx+' CC='+cxx.replace('g++','gcc')+' CPATH=/usr/include && /usr/local/python3.12.13/bin/python3 setup.py build_ext --inplace'
    with build.open('w') as log:
        result=subprocess.run(['bash','-lc',cmd],cwd=source,stdout=log,stderr=subprocess.STDOUT,timeout=360)
    if result.returncode:
        errors=[s for s in build.read_text(errors='replace').splitlines() if any(w in s.lower() for w in ('error:','fatal error','undefined reference'))]
        print(json.dumps(dict(status='HOST_BUILD_FAILED',npu_started=False,errors=errors[-6:],log=str(build))))
        raise SystemExit(1)
    binaries=list((source/'deep_gemm').glob('_C*.so'))
    assert len(binaries)==1
    record=dict(binary=str(binaries[0]),sha256=hashlib.sha256(binaries[0].read_bytes()).hexdigest(),compiler=cxx)
    (root/'host-build-pass.json').write_text(json.dumps(record,indent=2))

families=[Path('/dev/shm/tilexr-warm20-measure80-4abdd6b8-2f00de73-v1'),Path('/dev/shm/tilexr-row27-2ac6b862f82d')]
headers=[];libraries=[]
for family in families:
    candidates=[family,family/'install',family/'sdk',family/'source',family/'src']
    if family.is_dir():candidates += [p for p in family.iterdir() if p.is_dir()][:20]
    for base in candidates:
        header=base/'include/tilexr/comm/udma/device/api.h'
        if header.is_file():headers.append(dict(root=str(base),header_sha256=hashlib.sha256(header.read_bytes()).hexdigest()))
        for name in ('lib/libtile-comm.so','lib64/libtile-comm.so','src/comm/libtile-comm.so'):
            library=base/name
            if library.is_file():
                symbols=subprocess.run(['nm','-D','--defined-only',str(library)],capture_output=True,text=True,timeout=12).stdout
                required=['TileXRCommInitRankWithSharedQpDomain','TileXRGetCommArgsHost','TileXRUDMAGetSharedQpPortCounts','TileXRCommDestroy']
                exports={name:name in symbols for name in required}
                exports['HostAllGatherTimeout']='TileXRCommHostAllGatherTimeout' in symbols
                libraries.append(dict(file=str(library),sha256=hashlib.sha256(library.read_bytes()).hexdigest(),exports=exports))
record=dict(status='HOST_BUILD_PASS',npu_started=False,root=str(root),source_sha256=expected,host=json.loads((root/'host-build-pass.json').read_text()),headers=headers,libraries=libraries)
(root/'cpu-prepared.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
