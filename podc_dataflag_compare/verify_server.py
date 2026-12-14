"""Verify both branch snapshots, artifacts, native cache keys and imports without NPU init."""
from pathlib import Path
import hashlib,json,os,subprocess,sys
from constants import COMMITS,ARTIFACTS,CANN as CANN_PATH
import cache_tools
ROOT=Path(__file__).parent;CANN=Path(CANN_PATH)

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main():
 rows=[]
 for branch,commit in COMMITS.items():
  task=Path(ARTIFACTS[branch]);snapshot=task/'snapshot';ready=json.loads((task/'jit/prepared.json').read_text());manifest=json.loads((snapshot/'source-manifest.json').read_text())
  assert manifest['commit']==commit and not manifest.get('source_modified') and manifest.get('source_patch') is None
  for name,digest in manifest['files'].items():assert sha(snapshot/name)==digest,name
  assert ready['world']==64 and ready['batch_sizes']==[256,512,1024] and ready['native_cache_key_check']=='PASS' and len(ready['entries'])==8
  assert {(e['bs'],e['dispatch_urma'],e['combine_urma'],e['timer']) for e in ready['entries'] if 'bs' in e}=={(bs,d,d,False) for bs in [256,512,1024] for d in [False,True]}
  assert ready['snapshot']==str(snapshot) and ready['compiler_info']==cache_tools.compiler_info(CANN)
  native=next((snapshot/'deep_gemm').glob('_C*.so'));assert sha(native)==ready['extension_sha256']
  expected=(128,512) if branch=='faststart' else (256,256)
  for entry in ready['entries']:
   folder=task/'jit/cache'/entry['entry'];meta=json.loads((folder/'meta.json').read_text())
   assert entry['native_cache_key_verified'] and (folder/'.committed').is_file() and sha(folder/'kernel.o')==entry['sha256']
   assert cache_tools.cache_key((folder/'kernel.asc').read_bytes().decode(),meta)==entry['entry'].split('.',1)[1]
   if 'bs' in entry:
    assert not entry['timer']
    if branch=='dataflag':assert (entry['block_m'],entry['block_n'])==expected
    else:assert '// MegaMoE geometry: M128 N512 ' in (folder/'kernel.asc').read_text()
  for tool in ['bisheng','ld.lld']:assert subprocess.run([str(task/'jit/runtime-cann/bin'/tool),'--forbidden-compile'],capture_output=True).returncode==78
  env=dict(os.environ,PYTHONPATH=str(snapshot),DG_JIT_CACHE_DIR=str(task/'jit'),PYTHONDONTWRITEBYTECODE='1',TMPDIR=str(ROOT/'scratch/verify'))
  Path(env['TMPDIR']).mkdir(parents=True,exist_ok=True)
  env['LD_LIBRARY_PATH']=str(CANN/'tools/hcc/aarch64-target-linux-gnu/lib64')+':'+env.get('LD_LIBRARY_PATH','')
  p=subprocess.run([sys.executable,'-B','-c','import torch,torch_npu,deep_gemm;assert not torch.npu.is_initialized();print("IMPORT_WITHOUT_NPU_OK")'],cwd=snapshot,env=env,capture_output=True,text=True,timeout=40)
  assert p.returncode==0,'Host import failed: '+p.stderr[-1600:]
  rows.append(dict(branch=branch,commit=commit,native_sha256=sha(native),cache_entries=8,source_matches=True,source_modified=False,host_import_without_npu=True,runtime_compile_guard_verified=True,geometry=dict(block_m=expected[0],block_n=expected[1])))
 print(json.dumps(dict(pass_=True,branches=rows,npu_initialized=False)))

if __name__=='__main__':main()
