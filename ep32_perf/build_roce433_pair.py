"""Build pinned feat/roce-support on each host, using verified local SDKs."""
import pathlib,runpy,subprocess,json,shlex,concurrent.futures,hashlib
REV='433ecd2a25a34c82fd4f77668c4f722dace03cfe'
REMOTE=r'''
import pathlib,subprocess,json,sys,hashlib,os,shutil
r=pathlib.Path('/root/deepep-build-validation/roce433-pair6473-v1');r.mkdir(parents=True,exist_ok=False)
b=sys.stdin.buffer.read();assert hashlib.sha256(b).hexdigest()==SHA
(r/'product.bundle').write_bytes(b);status={'root':str(r),'revision':REV,'status':'PREPARING','device_launch':False}
def save(): (r/'build-result.json').write_text(json.dumps(status))
def run(phase,args,cwd=None,env=None,timeout=180):
 status['phase']=phase;save()
 with (r/(phase+'.log')).open('wb') as f:p=subprocess.run(list(map(str,args)),cwd=cwd,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
 assert p.returncode==0,phase+' failed'
try:
 src=r/'source';run('clone',['git','clone','--no-checkout',r/'product.bundle',src]);run('checkout',['git','-C',src,'checkout','--detach',REV])
 assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD'],text=True).strip()==REV
 for name in ['shmem','catlass','deep_jit','fmt']:
  pin=subprocess.check_output(['git','-C',str(src),'ls-tree','HEAD','third-party/'+name],text=True).split()[2];seed=pathlib.Path(SEED)/'third-party'/name
  assert subprocess.check_output(['git','-C',str(seed),'rev-parse','HEAD'],text=True).strip()==pin
  dest=src/'third-party'/name
  run(name+'-clone',['git','clone','--no-hardlinks','--no-checkout',seed,dest]);run(name+'-checkout',['git','-C',dest,'checkout','--detach',pin])
 sdk=pathlib.Path(SDK);manifest=json.loads((sdk/'deepep-sdk.json').read_text());assert manifest['revision']=='b41a8fa560b03ddfd9001052cd6002c6a28de809' and manifest['build']['cann_version']=='9.3.0'
 e=subprocess.check_output(['bash','-c','source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null; env -0']).decode();env=dict(x.split('=',1) for x in e.split('\0') if '=' in x)
 for k in ['LD_PRELOAD','PYTHONPATH','RANK','WORLD_SIZE','LOCAL_RANK','LOCAL_WORLD_SIZE']:env.pop(k,None)
 (r/'jit-cache').mkdir();(r/'wheels').mkdir()
 env.update(SHMEM_ROOT=str(sdk),EP_JIT_CACHE_DIR=str(r/'jit-cache'),DEEPEP_NPU_ARCH='Ascend950',DEEPEP_BUILD_TYPE='Release',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',DEEPEP_LL_REFERENCE_PROFILE='OFF',TORCH_DEVICE_BACKEND_AUTOLOAD='0',MAX_JOBS='4',CMAKE_BUILD_PARALLEL_LEVEL='4',CCACHE_DISABLE='1',PIP_NO_INDEX='1',PIP_DISABLE_PIP_VERSION_CHECK='1')
 run('wheel',[PY,'-m','pip','wheel','--no-deps','--no-build-isolation','--no-cache-dir','--wheel-dir',r/'wheels','.'],cwd=src,env=env,timeout=1800)
 wheels=list((r/'wheels').glob('*.whl'));assert len(wheels)==1
 run('venv',[PY,'-m','venv','--system-site-packages',r/'runtime'],env=env)
 py=r/'runtime/bin/python';run('install',[py,'-m','pip','install','--no-index','--no-deps','--ignore-installed',wheels[0]],env=env)
 env['LD_LIBRARY_PATH']=str(sdk/'lib')+':'+env.get('LD_LIBRARY_PATH','')
 run('cpu-import',[py,'-c','import torch,torch_npu,deep_ep; assert not torch.npu.is_initialized()'],cwd=r,env=env)
 status.update(status='ROCE433_CPU_BUILD_PASS',wheel_sha256=hashlib.sha256(wheels[0].read_bytes()).hexdigest(),python=str(py),SHMEM_ROOT=str(sdk),launcher_sha256=hashlib.sha256((src/'tests/elastic/test_ep_low_latency.py').read_bytes()).hexdigest())
except Exception as e:status.update(status='BUILD_FAILED',error=type(e).__name__+': '+str(e)[:300])
save();print(json.dumps(status))
'''
def main():
 work=pathlib.Path('roce433-source-once');work.mkdir();repo=work/'repo.git'
 def git(args):
  r=subprocess.run(['git']+list(map(str,args)),capture_output=True,timeout=180)
  with (work/'git.log').open('ab') as f:f.write(r.stdout+r.stderr)
  assert r.returncode==0
  return r.stdout.decode().strip()
 git(['init','--bare',repo]);git(['--git-dir',repo,'fetch','https://github.com/qizhiliu0639/DeepEP.git',REV]);assert git(['--git-dir',repo,'rev-parse','FETCH_HEAD'])==REV
 assert git(['--git-dir',repo,'rev-parse','--is-shallow-repository'])=='false'
 git(['--git-dir',repo,'fsck','--full'])
 git(['--git-dir',repo,'update-ref','refs/heads/candidate',REV]);git(['--git-dir',repo,'bundle','create',(work/'product.bundle').resolve(),'refs/heads/candidate']);b=(work/'product.bundle').read_bytes();sha=hashlib.sha256(b).hexdigest()
 state=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(state/'productfa10-performance-driver.py'))
 def one(h):
  if h.endswith('.81'):seed='/root/deepep-build-validation/baseline807-host81-6473-v1/source';sdk=seed+'/third-party/shmem/install/shmem';py='/home/test_d_c_tyf/DeepEP-LL/.venv-ll-rdma/bin/python'
  else:seed='/root/deepep-build-validation/cann93-native-opt-three-b60180fa95c0/807/source';sdk='/root/deepep-build-validation/cann93-all-source-5ce4548d/source/third-party/shmem/install/shmem';py='/root/deepep-build-validation/cann93-native-opt-three-b60180fa95c0/807/runtime/env/bin/python'
  code=''.join(k+'='+repr(v)+'\n' for k,v in dict(SHA=sha,REV=REV,SEED=seed,SDK=sdk,PY=py).items())+REMOTE
  r=subprocess.run(list(m['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10','root@'+h,'python3 -c '+shlex.quote(code)],input=b,capture_output=True,timeout=2400);(work/(h+'.log')).write_bytes(r.stdout+r.stderr)
  return {'host':h,'ssh_exitcode':r.returncode,'result':json.loads(r.stdout.decode().strip().splitlines()[-1]) if r.returncode==0 else {'status':'TRANSPORT_FAILED'}}
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,['90.90.93.81','90.90.93.86']))
 pathlib.Path('roce433-build-results.json').write_text(json.dumps(rows));print(json.dumps({'revision':REV,'hosts':rows,'device_launch':False}));assert all(x['result']['status']=='ROCE433_CPU_BUILD_PASS' for x in rows)
if __name__=='__main__':main()
