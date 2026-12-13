"""No-NPU verification of source, artifacts, cache keys, loader and compiler guard."""
import contextlib,hashlib,io,json,os,subprocess,sys
from pathlib import Path
import cache_tools
ROOT=Path(__file__).parent
CANN=Path('/usr/local/Ascend/cann-9.3.0.P257')

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main():
 branches=[]
 for branch in ['faststart']:
  task=Path('/home/hzy/test-runs/pr43-faststart-6ed077d-64p-retry-20261213')/branch;snapshot=task/'snapshot';ready=json.loads((task/'jit/prepared.json').read_text());manifest=json.loads((snapshot/'source-manifest.json').read_text());assert manifest['commit']=='6ed077d7fc75c46ca328fd1b08f9997caa4ca719'
  assert not manifest.get('source_modified') and manifest.get('source_patch') is None
  for name,digest in manifest['files'].items():assert sha(snapshot/name)==digest,name
  native=next((snapshot/'deep_gemm').glob('_C*.so'));assert sha(native)==ready['extension_sha256']
  assert ready['compiler_info']==cache_tools.compiler_info(CANN)
  for row in ready['entries']:
   cache=task/'jit/cache'/row['entry'];meta=json.loads((cache/'meta.json').read_text());assert (cache/'.committed').is_file() and sha(cache/'kernel.o')==row['sha256']
   assert cache_tools.cache_key((cache/'kernel.asc').read_text(),meta)==row['entry'].split('.',1)[1]
  assert ready['world']==64 and ready['batch_sizes']==[256,512,1024]
  assert ready['default_fast_start']==dict(pre_packets=8,send_cores=32,experts=1,chunks=1)
  assert len(ready['entries'])==8 and ready['native_cache_key_check']=='PASS'
  assert {(e['bs'],e['dispatch_urma'],e['combine_urma'],e['timer']) for e in ready['entries'] if 'bs' in e}=={(bs,d,d,False) for bs in (256,512,1024) for d in (False,True)}
  assert all(e['native_cache_key_verified'] for e in ready['entries'])
  for name in ['bisheng','ld.lld']:assert subprocess.run([str(task/'jit/runtime-cann/bin'/name),'--forbidden-compile'],capture_output=True).returncode==78
  env=dict(os.environ,PYTHONPATH=str(snapshot),PYTHONDONTWRITEBYTECODE='1',DG_JIT_CACHE_DIR=str(task/'jit'))
  env['LD_LIBRARY_PATH']=str(CANN/'tools/hcc/aarch64-target-linux-gnu/lib64')+':'+env.get('LD_LIBRARY_PATH','')
  p=subprocess.run([sys.executable,'-c','import torch,torch_npu,deep_gemm; assert not torch.npu.is_initialized(); print("HOST_IMPORT_NO_NPU_OK")'],cwd=snapshot,env=env,capture_output=True,text=True,timeout=35)
  assert p.returncode==0,'Host import failed: '+p.stderr[-1800:]
  driver=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=12);assert driver.returncode==0,'Container cannot query the driver'
  branches.append(dict(driver_query_ok=True,branch=branch,commit=manifest['commit'],native_sha256=sha(native),cache_entries=8,source_matches=True,source_modified=False,source_patch=None,runtime_compile_guard_verified=True,host_import_without_npu=True,native_cache_key_check='PASS',dispatch_urma_write_variants=[256,512,1024]))
 result=dict(pass_=True,branches=branches,npu_initialized=False)
 (ROOT/'runtime-verified.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

if __name__=='__main__':main()
