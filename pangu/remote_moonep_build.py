"""Build main's MoonEP and standalone kernels with the installed CANN; no device workload."""
import hashlib
import json
import pathlib
import shlex
import subprocess
import sys
import tarfile

archive,expected,commit=sys.argv[1:]
archive=pathlib.Path(archive)
assert hashlib.sha256(archive.read_bytes()).hexdigest()==expected
root=pathlib.Path.home()/'work/tilexr_moonep_validation/ma-2'/commit
root.mkdir(parents=True,exist_ok=True)
source=root/'TileXR'
if not source.exists():
 source.mkdir()
 with tarfile.open(archive) as tar: tar.extractall(source,filter='data')
 (root/'source.json').write_text(json.dumps({'commit':commit,'archive_sha256':expected}))
else:
 assert json.loads((root/'source.json').read_text())=={'commit':commit,'archive_sha256':expected}
prefix=root/'install'
build=root/'build'
options=['-DCMAKE_BUILD_TYPE=Release','-DCMAKE_INSTALL_PREFIX='+str(prefix),'-DBUILD_TESTING=OFF',
 '-DTILEXR_BUILD_TESTS=OFF','-DTILEXR_BUILD_UNITEST=OFF','-DTILEXR_BUILD_MOONEP=ON',
 '-DTILEXR_BUILD_MOONEP_PLANNER=ON','-DTILEXR_BUILD_DIAGNOSTICS=ON','-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950DT']
for stage in ('DISPATCH','PLANNER','PLANNER_V2','COMBINE_V2','PREFETCH_WEIGHT','REDUCE_GRAD'):
 options.append('-DTILEXR_MOONEP_'+stage+'_SOC_TYPE=Ascend950DT')
script='set -e\nsource '+shlex.quote(str(source/'scripts/common_env.sh'))+'\n'
script+='cmake -S '+shlex.quote(str(source))+' -B '+shlex.quote(str(build))+' '+shlex.join(options)+'\n'
script+='cmake --build '+shlex.quote(str(build))+' --parallel 8\n'
script+='cmake --install '+shlex.quote(str(build))+'\n'
log=root/'build.log'
with log.open('wb') as out:
 result=subprocess.run(['bash','-c',script],stdout=out,stderr=subprocess.STDOUT,timeout=900)
summary={'status':'PASS' if result.returncode==0 else 'FAIL','exit_code':result.returncode,
 'source_commit':commit,'source':str(source),'prefix':str(prefix),'build_log':str(log),'device_work_launched':False}
if result.returncode==0:
 artifacts=[p for p in prefix.rglob('*') if p.is_file() and ('.so' in p.name or p.suffix=='.o')]
 summary['artifacts']=[{'path':str(p),'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in artifacts]
 assert any('libtilexr-moonep.so' in p.name for p in artifacts)
 assert any('dispatch_kernel.o' in p.name for p in artifacts)
else:
 summary['tail']=[s[:1000] for s in log.read_text(errors='replace').splitlines()[-28:]]
(root/'build-result.json').write_text(json.dumps(summary,indent=2))
print(json.dumps(summary))
sys.exit(result.returncode)
