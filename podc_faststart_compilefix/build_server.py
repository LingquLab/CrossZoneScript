"""Host and device compilation before occupancy checks; no NPU allocations."""
import hashlib,json,os,re,shlex,shutil,subprocess,sys,tarfile,time
from pathlib import Path
from offline_cache import prepare
from compile_fix import apply

CANN=Path('/usr/local/Ascend/cann-9.3.0.P257')
ROOT=Path(__file__).parent

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main():
 records=[]
 for name in ['faststart']:
  task=ROOT/name;task.mkdir(exist_ok=True);log=task/'host-build.log';began=time.monotonic()
  r=dict(branch=name,pass_=False,stage='extract_source',source_modified=False,npu_initialized=False,host_build_log=str(log))
  try:
   src=task/'source.tar.gz';snapshot=task/'snapshot'
   if not snapshot.exists():
    snapshot.mkdir()
    with tarfile.open(src) as archive:archive.extractall(snapshot,filter='data')
   manifest=apply(snapshot);r.update(commit=manifest['commit'],source_modified=True,source_patch=manifest['source_patch'])
   for path,digest in manifest['files'].items():assert sha(snapshot/path)==digest,path
   candidates=[str(CANN/'tools/hcc/bin/aarch64-target-linux-gnu-g++'),shutil.which('g++')]
   for base in ['/usr/local','/opt/rh','/opt']:
    candidates += [str(p) for p in Path(base).glob('gcc*/bin/g++')]+[str(p) for p in Path(base).glob('gcc*/root/usr/bin/g++')]
   cxx=None
   for compiler in dict.fromkeys(c for c in candidates if c and Path(c).is_file()):
    p=subprocess.run([compiler,'-std=c++20','-x','c++','-','-o',str(task/'format-probe')],input='#include <format>\nint main(){auto s=std::format("{}",1);}\n',capture_output=True,text=True,timeout=20)
    if p.returncode==0:cxx=compiler;break
   assert cxx,'No existing C++20 std::format compiler found'
   runtime_lib=subprocess.check_output([cxx,'-print-file-name=libstdc++.so.6'],text=True).strip()
   r.update(stage='host_build',cxx=cxx,cxx_runtime_dir=str(Path(runtime_lib).resolve().parent))
   env=dict(os.environ,CXX=cxx,MAX_JOBS='4',DG_USE_LOCAL_VERSION='0',PYTHONDONTWRITEBYTECODE='1')
   env['LD_LIBRARY_PATH']=r['cxx_runtime_dir']+':'+env.get('LD_LIBRARY_PATH','')
   if Path('/usr/include/elfutils/libdwfl.h').is_file():env['CPATH']='/usr/include'+(':'+env['CPATH'] if env.get('CPATH') else '')
   prior=json.loads((task/'prepare-result.json').read_text()) if (task/'prepare-result.json').is_file() else {}
   extensions=list((snapshot/'deep_gemm').glob('_C*.so'))
   reused=bool(extensions and prior.get('commit')==manifest['commit'] and prior.get('native_sha256')==sha(extensions[0]))
   r['host_extension_reused']=reused
   if not reused:
    with log.open('w') as stream:
     p=subprocess.run([sys.executable,'setup.py','build_ext','--inplace'],cwd=snapshot,env=env,stdout=stream,stderr=subprocess.STDOUT,timeout=500)
    assert p.returncode==0,'Host build failed: '+str(log)
   r['native_sha256']=sha(next((snapshot/'deep_gemm').glob('_C*.so')))
   r['stage']='offline_device_compile'
   os.environ['CXX']=cxx
   ready=prepare(task,CANN);r['prepared_cache']=ready
   for path,digest in manifest['files'].items():assert sha(snapshot/path)==digest,'source changed: '+path
   archive_path=ROOT/(name+'-prepared.tar.gz')
   with tarfile.open(archive_path,'w:gz',compresslevel=2) as archive:
    for path in [snapshot,task/'jit']:
     archive.add(path,arcname=str(path.relative_to(ROOT)),filter=lambda info:None if '/build/' in info.name or '/__pycache__/' in info.name else info)
   r.update(stage='offline_prepared',pass_=True,archive=str(archive_path),archive_sha256=sha(archive_path),archive_bytes=archive_path.stat().st_size)
  except Exception as exc:
   r.update(error_type=type(exc).__name__,error=str(exc)[-1200:])
   r['first_errors']=[line[:900] for f in [log,task/'workspace-build.log',*sorted((task/'jit').glob('offline-*/build.log'))] if f.is_file() for line in f.read_text(errors='replace').splitlines() if any(v in line for v in ['error:','fatal error:','RuntimeError:'])][:8]
  r['seconds']=round(time.monotonic()-began,3);(task/'prepare-result.json').write_text(json.dumps(r,indent=2));records.append(r)
  if not r['pass_']:break
 result=dict(stage='fast_start_offline_preparation',pass_=len(records)==1 and all(r['pass_'] for r in records),branches=records,npu_operator_launched=False,occupancy_checked=False)
 (ROOT/'prepare-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

if __name__=='__main__':main()
