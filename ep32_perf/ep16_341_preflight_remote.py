import pathlib,json,subprocess,hashlib,os
R=pathlib.Path('/root/deepep-build-validation/ep16-341e617c46f8-v1');R.mkdir(exist_ok=True,parents=True)
# Read-only device/environment inspection; no build, import-device init, or launcher.
def run(name,args,timeout=60):
 p=subprocess.run(args,capture_output=True,text=True,timeout=timeout);(R/(name+'.stdout')).write_text(p.stdout);(R/(name+'.stderr')).write_text(p.stderr);return p
q=pathlib.Path('/root/tilexr-build-validation/mxfp8-nosend-504e55e387f4-v1/result.json');x=json.loads(q.read_text());assert x['status']=='PASS' and len(x['runs'])==2 and all(x['post-'+r['stage']+'_exit']==0 for r in x['runs'])
checker=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1/check_npu_status.py');assert hashlib.sha256(checker.read_bytes()).hexdigest()=='7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
env={'version':1,'environments':[{'name':'ep16-host81-all','ssh':'local','devices':list(range(16))}]};f=R/'env_list.json';f.write_text(json.dumps(env));p=run('occupancy',['/usr/bin/python3',str(checker),str(f)],120)
occ=json.loads(p.stdout) if p.stdout.strip().startswith('{') else {};health=[]
for d in range(16):
 h=run('health-'+str(d),['npu-smi','info','-t','health','-i',str(d)],15);health.append({'device':d,'exit':h.returncode,'text':h.stdout.strip()[-180:]})
ref=pathlib.Path('/home/zhangyongtao/code_gm/tmp_results/deepep-ubxo13-bs32-c75ae855-first-20261203');seed=pathlib.Path('/root/deepep-build-validation/baseline807-host81-6473-v1/source')
paths=[ref,ref/'environment.sh',ref/'prompt-env/packages/bin/python',ref/'packages',seed,seed/'third-party/shmem/install/shmem',pathlib.Path('/home/test_d_c_tyf/DeepEP-LL/.venv-ll-rdma/bin/python')]
probes={str(z):z.exists() for z in paths}
versions=[]
for py in [ref/'prompt-env/packages/bin/python',pathlib.Path('/home/test_d_c_tyf/DeepEP-LL/.venv-ll-rdma/bin/python')]:
 if py.exists():
  cmd="import json,sys,os;os.environ['TORCH_DEVICE_BACKEND_AUTOLOAD']='0';import torch,torch_npu;print(json.dumps({'python':sys.version.split()[0],'executable':sys.executable,'torch':torch.__version__,'torch_npu':torch_npu.__version__,'torch_path':torch.__file__,'npu_initialized':torch.npu.is_initialized()}))"
  z=run('python-'+str(len(versions)),[str(py),'-c',cmd],60);versions.append({'requested':str(py),'exit':z.returncode,'info':json.loads(z.stdout.splitlines()[-1]) if z.returncode==0 else z.stderr[-350:]})
meta=[]
for mf in [seed/'third-party/shmem/install/shmem/deepep-sdk.json',seed.parent/'build-result.json']:
 if mf.exists():
  v=json.loads(mf.read_text());meta.append({'path':str(mf),'revision':v.get('revision'),'status':v.get('status'),'SHMEM_ROOT':v.get('SHMEM_ROOT'),'python':v.get('python'),'build':v.get('build')})
result={'status':'PREFLIGHT_RECORDED','root':str(R),'revision':'341e617c46f8d19836f71510d49685749d02a3e3','occupancy_exit':p.returncode,'safe_to_use':occ.get('safe_to_use',False),'health':health,'paths':probes,'python':versions,'sdk':meta,'no_npu_launch':True,'no_compile':True};(R/'preflight.json').write_text(json.dumps(result,indent=2))
# Compact transport; full health details remain local.
result['health']=[{'device':z['device'],'exit':z['exit'],'text':z['text'][-70:]} for z in health]
t=json.dumps(result);assert len(t.encode())<3900;print(t)
