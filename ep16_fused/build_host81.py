"""Compile the immutable EP16 candidate on host .81, without NPU execution."""
import json, pathlib, subprocess
from transport import find_ssh
REMOTE = r'''
import hashlib,json,os,pathlib,re,shlex,signal,subprocess,time
REV='a2c66dcc19e94bd90cab7e58776741c2324a740d'
ROOT=pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host81-v1')
DONOR=pathlib.Path('/root/deepep-build-validation/ep16-wave-p3-clockv2-build-b9eaad1-host81-v1')
assert not ROOT.exists(),'Build root exists; read its receipt instead of replaying'
ROOT.mkdir()
state={'revision':REV,'host':'90.90.93.81','root':str(ROOT),'status':'RUNNING','phase':'configuration','device_launch':False,'checks':[]}
def save(): (ROOT/'build-receipt.json').write_text(json.dumps(state,indent=2))
def digest(path): return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def run(name,args,cwd=None,timeout=300):
 state['phase']=name;save()
 out=ROOT/(name+'.stdout.log');err=ROOT/(name+'.stderr.log')
 with out.open('w') as stdout,err.open('w') as stderr:
  p=subprocess.Popen([str(x) for x in args],cwd=cwd,stdout=stdout,stderr=stderr,start_new_session=True)
  try:code=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
   state.update(status='TIMED_OUT',exit_code=p.returncode);save();raise RuntimeError('Child command timeout: '+name)
 state['checks'].append({'name':name,'exit_code':code});save()
 if code:
  lines=(out.read_text(errors='replace')+'\n'+err.read_text(errors='replace')).splitlines()
  errors=[line[:400] for line in lines if re.search(r'error:|fatal:|Error:|RuntimeError:|CMake Error|FAILED:|No module named',line)]
  state['first_errors']=errors[:6];state['exit_code']=code;save();raise RuntimeError('Command failed: '+name)
def capture(args,timeout=30):return subprocess.check_output([str(x) for x in args],text=True,stderr=subprocess.PIPE,timeout=timeout).strip()
save()
try:
 cfg=json.loads((DONOR/'config.json').read_text());prior=json.loads((DONOR/'prepare-receipt.json').read_text())
 assert prior['status']=='PREPARED'
 cann=pathlib.Path(cfg['cann']);sdk=pathlib.Path(cfg['sdk']);py=pathlib.Path(prior['runtimes']['wave']['python'])
 assert (cann/'set_env.sh').is_file() and py.is_file() and (sdk/'deepep-sdk.json').is_file()
 identity=json.loads((sdk/'deepep-sdk.json').read_text());mode=identity['build']['hns_1825_pi_on_chip'];assert mode in [0,1]
 state.update(cann=str(cann),sdk=str(sdk),python=str(py),sdk_library_sha256=digest(sdk/'lib/libshmem.so'),sdk_identity_sha256=digest(sdk/'deepep-sdk.json'));save()
 source=ROOT/'source'
 run('candidate-fetch',['git','-c','credential.interactive=false','clone','--depth','1','--single-branch','--branch','personal/l00826879-ep16-fused-rdma','https://github.com/qizhiliu0639/DeepEP.git',source],timeout=180)
 assert capture(['git','-C',source,'rev-parse','HEAD'])==REV,'Fetched branch is not the approved immutable revision'
 lock=json.loads((source/'dependencies.lock.json').read_text());assert identity['revision']==lock['shmem']['revision'],'Existing SDK revision differs from candidate lock'
 run('locked-header-submodules',['git','-C',source,'submodule','update','--init','third-party/deep_jit','third-party/fmt'],timeout=240)
 state['source_head']=REV;state['source_tree']=capture(['git','-C',source,'rev-parse','HEAD^{tree}']);save()
 prefix='set -e\nsource '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null 2>&1\n'
 env={'ASCEND_HOME_PATH':str(cann),'SHMEM_ROOT':str(sdk),'DEEPEP_NPU_ARCH':'Ascend950','TORCH_DEVICE_BACKEND_AUTOLOAD':'0','CMAKE_BUILD_PARALLEL_LEVEL':'2','MAX_JOBS':'2','DEEPEP_BUILD_MEGAMOE':'OFF','DEEPEP_BUILD_EP_GMM_FUSED':'OFF','PIP_NO_INDEX':'1','PIP_DISABLE_PIP_VERSION_CHECK':'1','GIT_TERMINAL_PROMPT':'0'}
 for key,value in env.items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
 def shell(args):return ['bash','--noprofile','--norc','-c',prefix+shlex.join([str(x) for x in args])]
 compiler=next(p for p in [cann/'bin/bisheng',cann/'tools/bisheng_compiler/bin/bisheng'] if p.is_file())
 state['compiler_version']=capture(shell([compiler,'--version']))[:1600]
 includes=[source/'deep_ep/include',source/'csrc',sdk/'include',sdk/'src',sdk/'src/device',sdk/'src/device_simt']
 includes += [cann/p for p in ['include','x86_64-linux/include','x86_64-linux/asc/include','x86_64-linux/asc/include/adv_api','aarch64-linux/include','compiler/tikcpp','compiler/tikcpp/tikcfw','compiler/tikcpp/tikcfw/impl','compiler/tikcpp/tikcfw/interface','include/runtime','include/experiment/runtime','pkg_inc/runtime']]
 host_header=(source/'csrc/kernels/ep/dispatch.hpp').read_text()
 match=re.search(r'std::string source = std::format\(R"\((.*?)\)"',host_header,re.S);assert match
 template=match.group(1)
 arguments='x, expert_ids, expert_scales, expand_x_out, dynamic_scales_out, expert_token_nums_out, send_counts_out, token_type_out, destination_index_out, relay_read_index_out, source_mask_out, source_weights_out, input_scales, peer_ptrs, rdma_remote_base, rdma_stage_base, profile_out, rank_idx, num_tokens, physical_ranks_per_host, backend, stage_block_num, peer_mem_bytes, ffts_val, OrdinaryCoreContext()'
 for name,capacity,hidden,smooth in [('fp8-bs128',128,3584,False),('fp8-bs512',512,3584,False),('smooth-bs128',128,3584,True)]:
  shape=', '.join(map(str,[16,capacity,hidden*2 if smooth else hidden,8,384,56,248*1024,4]))+', '+('false, true' if smooth else 'true, false')+', true, true'
  code=template.replace('{{','{').replace('}}','}').replace('{}',shape,1).replace('{}',arguments,1)
  for slot in range(4):
   code+='\nextern "C" __sk__ __vector__ void dispatch_jit_sk'+str(slot)+'(const DispatchArgs* args, sk::SkSystemArgs* system_args) { dispatch_impl_sk<'+shape+', '+str(slot)+'>(args, system_args); }\n'
  code+='\nSK_BIND(dispatch_jit, 0, dispatch_jit_sk0, dispatch_jit_sk1, dispatch_jit_sk2, dispatch_jit_sk3);\n'
  unit=ROOT/(name+'.asc');unit.write_text(code);obj=ROOT/(name+'.o')
  args=[compiler,'-O2','-std=c++17','-xasc','--npu-arch=dav-3510','--cce-auto-infer-kernel-type=false','-fPIC','-c',unit,'-o',obj,'-DCATLASS_ARCH=3510','-DUSE_SIMT','-DL2_CACHE_HINT','-DDEEPEP_LL_RDMA=1','-DDEEPEP_EP16_DISPATCH=1','-DACLSHMEMI_RDMA_K_BACKEND_HNS_1825=1','-DACLSHMEMI_HNS_1825_PI_ON_CHIP='+str(mode)]
  args+=['-I'+str(p) for p in includes if p.is_dir()]
  run('device-'+name,shell(args),source,timeout=360)
  assert obj.is_file() and obj.stat().st_size>0
  state.setdefault('device_objects',[]).append({'shape':name,'bytes':obj.stat().st_size,'sha256':digest(obj),'source_sha256':digest(unit)});save()
 wheels=ROOT/'wheels';wheels.mkdir()
 run('native-wheel',shell([py,'-m','pip','wheel','--no-deps','--no-build-isolation','--no-cache-dir','--wheel-dir',wheels,'.']),source,timeout=2100)
 artifacts=list(wheels.glob('*.whl'));assert len(artifacts)==1
 state['wheel']={'file':str(artifacts[0]),'bytes':artifacts[0].stat().st_size,'sha256':digest(artifacts[0])}
 state['tracked_changes']=capture(['git','-C',source,'status','--porcelain','--untracked-files=no'])
 assert not state['tracked_changes'],'Candidate tracked source changed during build'
 state.update(status='PASS',phase='complete');save()
except Exception as exc:
 if state['status']!='TIMED_OUT':state['status']='FAIL'
 state['error_type']=type(exc).__name__;state['error']=str(exc)[:500];save()
text=json.dumps(state,separators=(',',':'));assert len(text.encode())<12000
print(text)
raise SystemExit(0 if state['status']=='PASS' else 1)
'''
p=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=REMOTE,text=True,capture_output=True,timeout=3450)
pathlib.Path('host81-build.stdout.log').write_text(p.stdout,encoding='utf-8')
pathlib.Path('host81-build.stderr.log').write_text(p.stderr,encoding='utf-8')
try:data=json.loads(p.stdout)
except ValueError:raise RuntimeError('Build execution output unavailable; read saved build-receipt.json before retry')
if p.returncode:
 summary={key:data[key] for key in ['revision','host','root','status','phase','checks','error_type','error','first_errors'] if key in data}
 raise RuntimeError('Candidate compile failed; no NPU launched: '+json.dumps(summary,separators=(',',':'))[:3300])
assert data['status']=='PASS' and data['revision']=='a2c66dcc19e94bd90cab7e58776741c2324a740d'
print(json.dumps(data,separators=(',',':')))
