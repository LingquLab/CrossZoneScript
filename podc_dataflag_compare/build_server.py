"""Build candidate Host/device code and reuse pinned baseline artifacts, CPU only."""
from pathlib import Path
import hashlib,json,os,re,shutil,subprocess,sys,tarfile,time
from constants import COMMITS,CANN as CANN_PATH
from offline_cache import prepare
import cache_tools
ROOT=Path(__file__).parent;CANN=Path(CANN_PATH)
OLD=Path('/home/hzy/test-runs/pr43-faststart-6ed077d-64p-retry-20261213/faststart')

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def main():
 records=[]
 for branch in ['faststart','dataflag']:
  task=ROOT/branch;task.mkdir(exist_ok=True);snapshot=task/'snapshot';began=time.monotonic();log=task/'host-build.log'
  record=dict(branch=branch,commit=COMMITS[branch],pass_=False,stage='source',source_modified=False,npu_initialized=False)
  try:
   if not snapshot.exists():
    if branch=='faststart':shutil.copytree(OLD/'snapshot',snapshot,ignore=shutil.ignore_patterns('build','__pycache__'))
    else:
     snapshot.mkdir()
     with tarfile.open(ROOT/'dataflag-source.tar.gz') as archive:archive.extractall(snapshot,filter='data')
   manifest=json.loads((snapshot/'source-manifest.json').read_text());assert manifest['commit']==COMMITS[branch]
   assert not manifest.get('source_modified') and manifest.get('source_patch') is None
   for name,digest in manifest['files'].items():assert sha(snapshot/name)==digest,name
   cxx=str(CANN/'tools/hcc/bin/aarch64-target-linux-gnu-g++');runtime=subprocess.check_output([cxx,'-print-file-name=libstdc++.so.6'],text=True).strip()
   scratch=ROOT/'scratch/build';scratch.mkdir(parents=True,exist_ok=True)
   env=dict(os.environ,CXX=cxx,MAX_JOBS='4',DG_USE_LOCAL_VERSION='0',PYTHONDONTWRITEBYTECODE='1',TMPDIR=str(scratch),TMP=str(scratch),TEMP=str(scratch),TORCH_EXTENSIONS_DIR=str(scratch/'torch'))
   env['LD_LIBRARY_PATH']=str(Path(runtime).resolve().parent)+':'+env.get('LD_LIBRARY_PATH','')
   env['CPATH']='/usr/include'+(':'+env['CPATH'] if env.get('CPATH') else '')
   extensions=list((snapshot/'deep_gemm').glob('_C*.so'))
   if branch=='faststart':
    old_ready=json.loads((OLD/'jit/prepared.json').read_text());assert extensions and sha(extensions[0])==old_ready['extension_sha256']
    assert cache_tools.compiler_info(CANN)==old_ready['compiler_info']
    for entry in old_ready['entries']:
     source=OLD/'jit/cache'/entry['entry'];target=task/'jit/cache'/entry['entry'];assert sha(source/'kernel.o')==entry['sha256']
     if not target.exists():target.parent.mkdir(parents=True,exist_ok=True);shutil.copytree(source,target)
     meta=json.loads((target/'meta.json').read_text());meta['config']['python_library_root']=str(snapshot/'deep_gemm');meta['config']['include_dirs']=[str(snapshot/'deep_gemm/include')];(target/'meta.json').write_text(json.dumps(meta,indent=2))
   elif not extensions:
    record['stage']='host_build'
    with log.open('w') as output:p=subprocess.run([sys.executable,'setup.py','build_ext','--inplace'],cwd=snapshot,env=env,stdout=output,stderr=subprocess.STDOUT,timeout=600)
    assert p.returncode==0,'Host build failed: '+str(log)
   record['stage']='offline_device_compile';ready=prepare(task,CANN)
   assert {(e['bs'],e['dispatch_urma'],e['combine_urma'],e['timer']) for e in ready['entries'] if 'bs' in e}=={(bs,d,d,False) for bs in [256,512,1024] for d in [False,True]}
   expected=(128,512) if branch=='faststart' else (256,256)
   assert all((e['block_m'],e['block_n'])==expected for e in ready['entries'] if 'bs' in e)
   for name,digest in manifest['files'].items():assert sha(snapshot/name)==digest,'source modified: '+name
   archive_path=ROOT/(branch+'-prepared.tar.gz')
   with tarfile.open(archive_path,'w:gz',compresslevel=2) as archive:
    archive.add(snapshot,arcname=branch+'/snapshot',filter=lambda m:None if '/build/' in m.name or '/__pycache__/' in m.name else m)
    archive.add(task/'jit/prepared.json',arcname=branch+'/jit/prepared.json');archive.add(task/'jit/runtime-cann',arcname=branch+'/jit/runtime-cann')
    for entry in ready['entries']:archive.add(task/'jit/cache'/entry['entry'],arcname=branch+'/jit/cache/'+entry['entry'])
   record.update(stage='offline_prepared',pass_=True,native_sha256=ready['extension_sha256'],prepared_cache=ready,archive_sha256=sha(archive_path),archive_bytes=archive_path.stat().st_size,source_files=len(manifest['files']))
  except Exception as exc:
   record.update(error_type=type(exc).__name__,error=str(exc)[-1400:])
   logs=[log,task/'workspace-build.log',task/'native-cache-key-build.log',*sorted((task/'jit').glob('offline-*/build.log'))]
   record['first_errors']=[line[:1000] for p in logs if p.is_file() for line in p.read_text(errors='replace').splitlines() if any(marker in line for marker in ['error:','fatal error:','RuntimeError:'])][:6]
  record['seconds']=round(time.monotonic()-began,3);(task/'prepare-result.json').write_text(json.dumps(record,indent=2));records.append(record)
  if not record['pass_']:break
 result=dict(stage='dataflag64_offline_build',pass_=len(records)==2 and all(r['pass_'] for r in records),commits=COMMITS,branches=records,npu_initialized=False,resources_reserved=False)
 (ROOT/'build-state.json').write_text(json.dumps(result,indent=2));print(json.dumps(result));return 0 if result['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
