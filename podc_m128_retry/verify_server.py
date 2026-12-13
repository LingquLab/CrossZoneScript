"""No-NPU verification of source, artifacts, cache keys, loader and compiler guard."""
import contextlib,hashlib,io,json,os,subprocess,sys
from pathlib import Path
import cache_tools
ROOT=Path(__file__).parent
CANN=Path('/usr/local/Ascend/cann-9.3.0.P257')

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main():
 branches=[]
 for branch in ['m128']:
  task=Path('/home/hzy/test-runs/pr43-m256-m128-64p-20261213')/branch;snapshot=task/'snapshot';ready=json.loads((task/'jit/prepared.json').read_text());manifest=json.loads((snapshot/'source-manifest.json').read_text())
  assert manifest['commit']=='409f609c672d16b368ea97001daa91b7e8c94012' and not manifest.get('source_modified') and manifest.get('source_patch') is None
  assert ready['world']==64 and ready['batch_sizes']==[256,1024] and ready['native_cache_key_check']=='PASS'
  assert ready['snapshot']==str(snapshot)
  required={(bs,urma,False) for bs in [256,1024] for urma in [False,True]}
  assert required <= {(e['bs'],e['combine_urma'],e['timer']) for e in ready['entries'] if 'bs' in e}
  assert all(not e.get('dispatch_urma',False) and e['block_m']==128 for e in ready['entries'] if 'bs' in e)
  for name,digest in manifest['files'].items():assert sha(snapshot/name)==digest,name
  native=next((snapshot/'deep_gemm').glob('_C*.so'));assert sha(native)==ready['extension_sha256']
  assert ready['compiler_info']==cache_tools.compiler_info(CANN)
  for row in ready['entries']:
   cache=task/'jit/cache'/row['entry'];meta=json.loads((cache/'meta.json').read_text());assert (cache/'.committed').is_file() and sha(cache/'kernel.o')==row['sha256']
   assert cache_tools.cache_key((cache/'kernel.asc').read_text(),meta)==row['entry'].split('.',1)[1]
  assert len(ready['entries'])==8
  for name in ['bisheng','ld.lld']:assert subprocess.run([str(task/'jit/runtime-cann/bin'/name),'--forbidden-compile'],capture_output=True).returncode==78
  env=dict(os.environ,PYTHONPATH=str(snapshot),PYTHONDONTWRITEBYTECODE='1',DG_JIT_CACHE_DIR=str(task/'jit'))
  env['LD_LIBRARY_PATH']=str(CANN/'tools/hcc/aarch64-target-linux-gnu/lib64')+':'+env.get('LD_LIBRARY_PATH','')
  p=subprocess.run([sys.executable,'-c','import torch,torch_npu,deep_gemm; assert not torch.npu.is_initialized(); print("HOST_IMPORT_NO_NPU_OK")'],cwd=snapshot,env=env,capture_output=True,text=True,timeout=35)
  assert p.returncode==0,'Host import failed: '+p.stderr[-1800:]
  branches.append(dict(branch=branch,commit=manifest['commit'],native_sha256=sha(native),cache_entries=8,source_matches=True,source_modified=False,source_patch=None,native_cache_key_check='PASS',world=64,batch_sizes=[256,1024],runtime_compile_guard_verified=True,host_import_without_npu=True))
 result=dict(pass_=True,branches=branches,npu_initialized=False)
 (ROOT/'runtime-verified.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

if __name__=='__main__':main()
