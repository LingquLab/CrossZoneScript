"""Verify fixed unpatched A/B sources, reused Host binary, and all required caches."""
import hashlib,json,os,subprocess,sys
from pathlib import Path
import cache_tools
ROOT=Path(__file__).parent;CANN=Path('/usr/local/Ascend/cann-9.3.0.P257')
COMMITS={'a':'6ed077d7fc75c46ca328fd1b08f9997caa4ca719','b':'2141ad22746e8f73b91269f172560acaf24e73aa'}
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def main():
 rows=[]
 for branch,commit in COMMITS.items():
  task=ROOT/branch;snapshot=task/'snapshot';manifest=json.loads((snapshot/'source-manifest.json').read_text());ready=json.loads((task/'jit/prepared.json').read_text())
  assert manifest['commit']==commit and not manifest.get('source_modified')
  for path,digest in manifest['files'].items():assert sha(snapshot/path)==digest,path
  native=next((snapshot/'deep_gemm').glob('_C*.so'));assert sha(native)==ready['extension_sha256']
  assert ready['compiler_info']==cache_tools.compiler_info(CANN) and ready['native_cache_key_check']=='PASS'
  needed={(256,True,True,False),(256,True,True,True),(256,False,False,False)}
  if branch=='b':needed.add((256,False,True,False))
  actual={(e['bs'],e['dispatch_urma'],e['combine_urma'],e['timer']) for e in ready['entries'] if 'bs' in e};assert needed==actual
  for e in ready['entries']:
   p=task/'jit/cache'/e['entry'];meta=json.loads((p/'meta.json').read_text())
   assert e['native_cache_key_verified'] and (p/'.committed').is_file() and sha(p/'kernel.o')==e['sha256']
   assert cache_tools.cache_key((p/'kernel.asc').read_bytes().decode(),meta)==e['entry'].split('.',1)[1]
  for name in ['bisheng','ld.lld']:assert subprocess.run([str(task/'jit/runtime-cann/bin'/name),'--forbidden-compile'],capture_output=True).returncode==78
  env=dict(os.environ,PYTHONPATH=str(snapshot),PYTHONDONTWRITEBYTECODE='1',DG_JIT_CACHE_DIR=str(task/'jit'))
  env['LD_LIBRARY_PATH']=str(CANN/'tools/hcc/aarch64-target-linux-gnu/lib64')+':'+env.get('LD_LIBRARY_PATH','')
  p=subprocess.run([sys.executable,'-c','import torch,torch_npu,deep_gemm; assert not torch.npu.is_initialized(); print("HOST_IMPORT_NO_NPU_OK")'],cwd=snapshot,env=env,capture_output=True,text=True,timeout=35)
  assert p.returncode==0,p.stderr[-1600:]
  rows.append(dict(branch=branch,commit=commit,source_modified=False,files_verified=len(manifest['files']),native_sha256=sha(native),cache_entries=len(ready['entries']),native_cache_key_check='PASS',runtime_compile_guard_verified=True,host_import_without_npu=True))
 result=dict(pass_=True,branches=rows,npu_initialized=False);(ROOT/'runtime-verified.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
if __name__=='__main__':main()
