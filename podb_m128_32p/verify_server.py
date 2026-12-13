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
  task=ROOT/branch;snapshot=task/'snapshot';ready=json.loads((task/'jit/prepared.json').read_text());manifest=json.loads((snapshot/'source-manifest.json').read_text())
  for name,digest in manifest['files'].items():assert sha(snapshot/name)==digest,name
  native=next((snapshot/'deep_gemm').glob('_C*.so'));assert sha(native)==ready['extension_sha256']
  assert ready['compiler_info']==cache_tools.compiler_info(CANN)
  for row in ready['entries']:
   cache=task/'jit/cache'/row['entry'];meta=json.loads((cache/'meta.json').read_text());assert (cache/'.committed').is_file() and sha(cache/'kernel.o')==row['sha256']
   assert cache_tools.cache_key((cache/'kernel.asc').read_text(),meta)==row['entry'].split('.',1)[1]
  assert len(ready['entries'])==6 and ready['world']==32
  for name in ['bisheng','ld.lld']:assert subprocess.run([str(task/'jit/runtime-cann/bin'/name),'--forbidden-compile'],capture_output=True).returncode==78
  env=dict(os.environ,PYTHONPATH=str(snapshot)+':'+str(ROOT/'deps'),PYTHONDONTWRITEBYTECODE='1',DG_JIT_CACHE_DIR=str(task/'jit'))
  env['LD_LIBRARY_PATH']=str(CANN/'tools/hcc/aarch64-target-linux-gnu/lib64')+':'+env.get('LD_LIBRARY_PATH','')
  p=subprocess.run([sys.executable,'-c','import torch,torch_npu,deep_gemm,tilelang,tvm_ffi,importlib.metadata; assert importlib.metadata.version("tilelang")=="0.1.15"; assert importlib.metadata.version("apache-tvm-ffi")=="0.1.12"; assert str(tilelang.__file__).startswith("'+str(ROOT/'deps')+'/"); assert str(tvm_ffi.__file__).startswith("'+str(ROOT/'deps')+'/"); assert not torch.npu.is_initialized(); import json; print("NPU_ENV_JSON "+json.dumps(dict(torch_version=torch.__version__,torch_npu_version=torch_npu.__version__,npu_initialized=torch.npu.is_initialized(),tilelang_version=importlib.metadata.version("tilelang"),tvm_ffi_version=importlib.metadata.version("apache-tvm-ffi"))))'],cwd=snapshot,env=env,capture_output=True,text=True,timeout=35)
  assert p.returncode==0,'Host import failed: '+p.stderr[-1800:]
  lines=[line.removeprefix('NPU_ENV_JSON ') for line in p.stdout.splitlines() if line.startswith('NPU_ENV_JSON ')]
  assert len(lines)==1,'Missing/ambiguous structured Host import result'
  environment=json.loads(lines[0]);assert environment['npu_initialized'] is False
  branches.append(dict(branch=branch,commit=manifest['commit'],native_sha256=sha(native),cache_entries=6,source_matches=True,environment=environment,runtime_compile_guard_verified=True,host_import_without_npu=True))
 result=dict(pass_=True,branches=branches,npu_initialized=False)
 (ROOT/'runtime-verified.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

if __name__=='__main__':main()
