import json, logging, pathlib, shlex, subprocess, tempfile
from run_pod94_99 import parse_9499_hosts, ssh_connect_host, ctr_exec, PYTHON_BIN
logging.disable(logging.CRITICAL)
REV='25cd25c5044393bae81dcf0d4c4457bfb4b12a88'
cache=pathlib.Path(tempfile.mkdtemp(prefix='sentinel-compile-'))
repo=cache/'repo'
def local(argv):
 p=subprocess.run(argv,capture_output=True,text=True,timeout=180)
 assert p.returncode==0, 'candidate preparation failed'
local(['git','clone','--quiet','--branch','codex/combine-sentinel-v10-upstream','https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git',str(repo)])
local(['git','-C',str(repo),'cat-file','-e',REV+'^{commit}'])
bundle=cache/'candidate.bundle'
local(['git','-C',str(repo),'bundle','create',str(bundle),'refs/heads/codex/combine-sentinel-v10-upstream'])
u,entries=parse_9499_hosts(); host,pw=entries[0]
root='/mnt/share/megamoe_compile_e261_'+REV[:8]
with ssh_connect_host(host,u,pw) as client:
 stdin,out,err=client.exec_command(shlex.join(['mkdir','-p',root]),timeout=20)
 stdin.close(); assert out.channel.recv_exit_status()==0
 with client.open_sftp() as sftp: sftp.put(str(bundle),root+'/candidate.bundle')
remote=r'''
import pathlib, subprocess, os, json
root=pathlib.Path(ROOT); repo=root/'source'
def run(argv,timeout):
 p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout)
 if p.returncode:
  print(json.dumps({'stage':argv[0:3],'rc':p.returncode,'tail':(p.stdout+p.stderr)[-2400:]}),flush=True)
  raise SystemExit(1)
 return p.stdout
if not (repo/'.git').exists(): run(['git','clone','--no-checkout',str(root/'candidate.bundle'),str(repo)],60)
run(['git','-C',str(repo),'checkout','--detach',REV],30)
assert run(['git','-C',str(repo),'rev-parse','HEAD'],10).strip()==REV
for sub,b in [('deep-jit','deep-jit.bundle'),('magic_enum','magic_enum.bundle')]:
 dest=repo/'third-party'/sub
 if not (dest/'.git').exists():
  run(['git','clone','/mnt/share/megamoe_ep64_v10/bundles/'+b,str(dest)],60)
 pin=run(['git','-C',str(repo),'rev-parse',REV+':third-party/'+sub],10).strip()
 run(['git','-C',str(dest),'checkout','--detach',pin],20)
run(['bash',str(repo/'scripts/package_megamoe_run.sh'),str(repo),REV,PYTHON,str(root/'build-cache')],600)
print(json.dumps({'stage':'host-extension','status':'PASS','revision':REV}),flush=True)
sdk=pathlib.Path(os.environ.get('ASCEND_HOME_PATH','/usr/local/Ascend/cann-9.3.0'))
compiler=sdk/'bin/bisheng'
if not compiler.exists(): compiler=pathlib.Path(run(['which','bisheng'],10).strip())
for urma,sync,capacity in [(0,0,256),(1,0,256),(1,5,1024)]:
 for timer in (0,1):
  name=f'u{urma}-s{sync}-t{timer}'
  src=root/(name+'.asc'); obj=root/(name+'.o')
  src.write_text(f'#define DEEP_GEMM_COMBINE_URMA {urma}\n#include <deep_gemm/mega_moe.hpp>\nstatic void __instantiate() {{ auto p = reinterpret_cast<void*>(&deep_gemm::mega_moe::mega_moe_impl<64,384,1,{capacity},6,5120,2304,true,0,bfloat16_t,false,{str(bool(timer)).lower()},{sync}>); }}\n')
  cmd=[str(compiler),'-O3','--npu-arch=dav-3510','--cce-aicore-only','-std=c++17','-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false','--cce-disable-vf-stack-reserved-ubuf','-I'+str(repo/'deep_gemm/include'),'-I'+str(sdk/'include'),'-I'+str(sdk/'aarch64-linux/asc/include/adv_api'),'-I'+str(sdk/'aarch64-linux/include/ascendc/include/adv_api'),str(src),'-o',str(obj)]
  run(cmd,240)
  assert obj.stat().st_size>0
  print(json.dumps({'stage':name,'status':'PASS','object_bytes':obj.stat().st_size}),flush=True)
print(json.dumps({'status':'PASS','revision':REV,'device_initialized':False,'kernel_launched':False}))
'''
remote='ROOT='+repr(root)+'\nREV='+repr(REV)+'\nPYTHON='+repr(PYTHON_BIN)+'\n'+remote
cmd='source /usr/local/Ascend/cann-9.3.0/set_env.sh && '+shlex.join([PYTHON_BIN,'-c',remote])
rc,out,err=ctr_exec(host,u,pw,cmd,timeout=2200)
print(out[-16000:])
if err: print(json.dumps({'stderr_excerpt':err[-1000:]}))
raise SystemExit(rc)
