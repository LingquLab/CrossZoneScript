"""Build the pinned public TileXR source offline into this experiment's private prefix for the public PR228 tick API."""
import hashlib
import json
import os
import pathlib
import shlex
import subprocess
import sys
import tarfile

archive=pathlib.Path(sys.argv[1])
expected,commit=sys.argv[2:]
if hashlib.sha256(archive.read_bytes()).hexdigest()!=expected:
 raise RuntimeError('TileXR archive checksum mismatch')
root=pathlib.Path.home()/'work/pangu_pr228_clock/ma-2'/commit
root.mkdir(parents=True,exist_ok=True)
source=root/'TileXR'
if not source.exists():
 source.mkdir()
 with tarfile.open(archive) as tar: tar.extractall(source,filter='data')
 (root/'source.json').write_text(json.dumps({'commit':commit,'archive_sha256':expected}))
else:
 if json.loads((root/'source.json').read_text())!={'commit':commit,'archive_sha256':expected}:
  raise RuntimeError('Existing build source differs; preserved')
build=root/'build'
prefix=root/'install'
script='set -e\nsource '+shlex.quote(str(source/'scripts/common_env.sh'))+'\n'
script+='cmake -S '+shlex.quote(str(source))+' -B '+shlex.quote(str(build))+' '+shlex.join([
 '-DCMAKE_BUILD_TYPE=Release','-DCMAKE_INSTALL_PREFIX='+str(prefix),'-DBUILD_TESTING=OFF',
 '-DTILEXR_BUILD_UNITEST=OFF','-DTILEXR_BUILD_DIAGNOSTICS=ON','-DTILEXR_BUILD_RDMA=OFF',
 '-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950DT'])+'\n'
script+='cmake --build '+shlex.quote(str(build))+' -j 8\n'
script+='cmake --install '+shlex.quote(str(build))+'\n'
log=root/'build.log'
with log.open('wb') as stream:
 p=subprocess.run(['bash','-c',script],stdout=stream,stderr=subprocess.STDOUT,timeout=600)
if p.returncode:
 lines=log.read_text(errors='replace').splitlines()
 print(json.dumps({'status':'FAIL','stage':'offline_build','exit_code':p.returncode,'log':str(log),'tail':lines[-45:]}))
 sys.exit(1)
libraries=list(prefix.glob('lib*/libtilexr-diagnostics.so'))+list(prefix.glob('lib*/libtile-comm.so'))
kernels=list(prefix.glob('lib*/tilexr/kernels/tilexr_diagnostics_op.o'))
if len(libraries)!=2 or len(kernels)!=1: raise RuntimeError('Expected installed runtime or clock artifact is absent')
symbols=subprocess.run(['nm','-D','--defined-only',str(prefix/'lib64/libtilexr-diagnostics.so')],
                       capture_output=True,text=True,check=True,timeout=15).stdout
assert ' TileXRClockSleepUntilTickAsync' in symbols
result={'status':'PASS','source_commit':commit,'source':str(source),'prefix':str(prefix),'build_log':str(log),
        'libraries':[{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in libraries],
        'kernel':{'path':str(kernels[0]),'sha256':hashlib.sha256(kernels[0].read_bytes()).hexdigest()},
        'soc':'Ascend950DT','npu_tests_run':False,'api':'TileXRClockSleepUntilTickAsync'}
(root/'build-result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
