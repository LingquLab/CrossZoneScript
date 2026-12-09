"""Trace first local synthetic token in private copied runtime; no production edits."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ns=runpy.run_path(str(HERE/'check_host84_token_local_only.py'),run_name='load_only')
code=ns['code'].replace('ep16-token-739850c-host84-local-check-v3','ep16-token-739850c-host84-compute-trace-v1')
trace=(HERE/'instrument_token_compute_trace.py').read_text()
code='TRACE_INSTRUMENT='+repr(trace)+'\n'+code
anchor="exec(DIAGNOSTICS,dict(root=case_root,p=prepared))"
inject=r'''
exec(DIAGNOSTICS,dict(root=case_root,p=prepared))
  import shutil,hashlib,re,shlex,subprocess
  runtime=case_root/'trace-runtime';donor=Path(prepared['runtimes']['wave']['python']).parents[1]
  shutil.copytree(donor,runtime,symlinks=True,ignore=shutil.ignore_patterns('__pycache__'))
  package=runtime/'lib/python3.11/site-packages/deep_ep';include=package/'include'
  header=include/'deep_ep/impls/ep/ubx_combine_ep16_token_kernel.hpp'
  original=header.read_text();instrument={};exec(TRACE_INSTRUMENT,instrument)
  header.write_text(instrument['instrument'](original))
  source=Path(prepared['runtimes']['wave']['source']);sdk=Path(cfg['sdk']);cann=Path(cfg['cann'])
  units=re.findall(r'R"\((.*?)\)"',(source/'csrc/kernels/ep/ep16_token.hpp').read_text(),re.S);assert len(units)==1
  unit=case_root/'trace.asc';unit.write_text(units[0])
  inc=[include,source/'deep_ep/include',source/'csrc',sdk/'include',sdk/'src',sdk/'src/device',sdk/'src/device_simt']
  inc += [cann/p for p in ['include','aarch64-linux/include','x86_64-linux/include','compiler/tikcpp','compiler/tikcpp/tikcfw','compiler/tikcpp/tikcfw/impl','compiler/tikcpp/tikcfw/interface','include/runtime','include/experiment/runtime','pkg_inc/runtime']]
  args=[str(cann/'bin/bisheng'),'-O2','-std=c++17','-xasc','--npu-arch=dav-3510','--cce-auto-infer-kernel-type=false','-fPIC','-c',str(unit),'-o',str(case_root/'trace.o'),'-DCATLASS_ARCH=3510','-DUSE_SIMT','-DL2_CACHE_HINT','-DDEEPEP_LL_RDMA=1','-DACLSHMEMI_RDMA_K_BACKEND_HNS_1825=1','-DACLSHMEMI_HNS_1825_PI_ON_CHIP=1']+['-I'+str(p) for p in inc if p.is_dir()]
  prefix='set -e\nsource '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null 2>&1\n'
  q=subprocess.run(['bash','--noprofile','--norc','-c',prefix+shlex.join(args)],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=120)
  (case_root/'trace-compile.log').write_text(q.stdout);assert q.returncode==0,'Diagnostic CANN compile failed'
  prepared['runtimes']=dict(prepared['runtimes']);prepared['runtimes']['wave']=dict(prepared['runtimes']['wave'],python=str(runtime/'bin/python'))
  (case_root/'prepare-receipt.json').write_text(json.dumps(prepared,indent=2))
'''.strip()
assert code.count(anchor)==1;code=code.replace(anchor,inject)
# Add a post-graph reader for synthetic diagnostic records. Copy is outside capture.
anchor='  entry.write_text(harness)'
reader=r'''
  helper=entry.parent/'token_trace_reader.py'
  helper.write_text("""import ctypes,json,os,struct
from pathlib import Path
def report(adapter):
 base=adapter.expert.data_ptr()-adapter.wave.plan.layout.required_bytes
 address=base+adapter.wave.plan.layout.control+1536*1024
 lib=ctypes.CDLL(str(Path(os.environ['ASCEND_HOME_PATH'])/'lib64/libascendcl.so'))
 copy=lib.aclrtMemcpy;copy.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int];copy.restype=ctypes.c_int
 data=ctypes.create_string_buffer(512);assert copy(data,512,ctypes.c_void_p(address),512,2)==0
 raw=data.raw
 result=dict(meta=list(struct.unpack_from('<16Q',raw,0)),input_bf16=list(struct.unpack_from('<16H',raw,128)),cast=list(struct.unpack_from('<8f',raw,192)),first_sum=list(struct.unpack_from('<8f',raw,256)),final_sum=list(struct.unpack_from('<8f',raw,320)),output_bf16=list(struct.unpack_from('<16H',raw,384)))
 print('TOKEN_COMPUTE_TRACE '+json.dumps(result),flush=True)
""")
  point="    reference.agree_check(lambda: torch.testing.assert_close(eager.cpu(), expected, **tolerance), args, rank)"
  assert harness.count(point)==1
  harness=harness.replace(point,"    if rank == 0:\n        from token_trace_reader import report\n        report(wave)\n"+point)
  entry.write_text(harness)
'''.strip('\n')
assert code.count(anchor)==1;code=code.replace(anchor,reader)
# Extract only bounded synthetic trace after the runner has exited, even on numerical failure.
anchor="save();text=json.dumps(state,separators=(',',':'))"
replacement="""log=root/'bs256/token-4x4-bs256-benchmark.log'
state['synthetic_trace']=[line[len('TOKEN_COMPUTE_TRACE '):] for line in log.read_text(errors='replace').splitlines() if line.startswith('TOKEN_COMPUTE_TRACE ')][:1] if log.exists() else []
save();text=json.dumps(state,separators=(',',':'))"""
assert code.count(anchor)==1;code=code.replace(anchor,replacement)
compile(code,'compute-trace','exec')
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
 Path('compute-trace.stdout.log').write_text(q.stdout);Path('compute-trace.stderr.log').write_text(q.stderr)
 if q.returncode:raise AssertionError('Compute trace diagnostic stopped; retain evidence: '+q.stdout[:3800])
 d=json.loads(q.stdout);print(json.dumps(d,separators=(',',':')))
