"""Private EP16 MTE clock-policy experiment; original binaries are untouched."""
import pathlib,json,runpy,subprocess
REMOTE=r'''
import pathlib,subprocess,json,os,hashlib
r=pathlib.Path('/root/deepep-build-validation/empty-clock81-6473-v1');r.mkdir(exist_ok=False)
base=pathlib.Path('/root/deepep-build-validation/ubxmatrix-o5-6473-v1');old=json.loads((base/'build-result.json').read_text());src=r/'source';state={'root':str(r),'status':'PREPARING','revision':old['revision'],'device_launch':False}
def run(phase,args,cwd=None,env=None,timeout=180):
 state['phase']=phase;(r/'build-result.json').write_text(json.dumps(state))
 with (r/(phase+'.log')).open('w') as log:p=subprocess.run([str(x) for x in args],cwd=cwd,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=timeout)
 assert p.returncode==0,phase+' failed'
try:
 run('clone',['git','clone','--no-hardlinks',base/'source',src])
 for name in ['shmem','catlass','deep_jit','fmt']:run('clone-'+name,['git','clone','--no-hardlinks',base/'source/third-party'/name,src/'third-party'/name])
 p=src/'csrc/ops/low_latency.cpp';text=p.read_text();assert text.count('!session.ll_rdma() ||')==3
 text='#include <cstdlib>\n'+text.replace('!session.ll_rdma() ||','(!session.ll_rdma() && !(session.world() == 16 && std::getenv("DEEPEP_EMPTY_CLOCK_EP16") != nullptr)) ||');p.write_text(text)
 state['patch_sha256']=hashlib.sha256(text.encode()).hexdigest();state['experiment']='EP16 MTE clock policy only; all other validation retained'
 raw=subprocess.check_output(['bash','-c','source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null; env -0']).decode();env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
 env.update(SHMEM_ROOT=old['SHMEM_ROOT'],DEEPEP_NPU_ARCH='Ascend950',DEEPEP_BUILD_TYPE='Release',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',DEEPEP_LL_REFERENCE_PROFILE='OFF',TORCH_DEVICE_BACKEND_AUTOLOAD='0',MAX_JOBS='4',CMAKE_BUILD_PARALLEL_LEVEL='4',PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1')
 (r/'wheels').mkdir();run('wheel',[old['python'],'-m','pip','wheel','--no-deps','--no-build-isolation','--no-cache-dir','--wheel-dir',r/'wheels','.'],cwd=src,env=env,timeout=1800)
 wheels=list((r/'wheels').glob('*.whl'));assert len(wheels)==1
 run('venv',[old['python'],'-m','venv','--system-site-packages',r/'runtime'],env=env)
 py=r/'runtime/bin/python';run('install',[py,'-m','pip','install','--no-index','--no-deps',wheels[0]],env=env)
 run('cpu-import',[py,'-c','import torch,torch_npu,deep_ep;assert not torch.npu.is_initialized()'],cwd=r,env=env)
 state.update(status='EMPTY_CLOCK_CPU_BUILD_PASS',python=str(py),SHMEM_ROOT=old['SHMEM_ROOT'],wheel_sha256=hashlib.sha256(wheels[0].read_bytes()).hexdigest())
except Exception as exc:state.update(status='BUILD_FAILED',error=str(exc)[:250])
(r/'build-result.json').write_text(json.dumps(state));print(json.dumps(state))
'''
def main():
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 p=subprocess.run(list(m['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10','root@90.90.93.81','python3 -'],input=REMOTE,capture_output=True,text=True,timeout=2400);assert p.returncode==0,p.stderr[-250:];d=json.loads(p.stdout);pathlib.Path('host81-empty-clock-build-receipt.json').write_text(json.dumps(d));print(json.dumps(d))
if __name__=='__main__':main()
