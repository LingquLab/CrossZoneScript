import pathlib,subprocess,json,os
R=pathlib.Path('/root/deepep-build-validation/ep16-341e617c46f8-v1')
def run(n,args):
 p=subprocess.run(args,capture_output=True,text=True,timeout=90);(R/(n+'.stdout')).write_text(p.stdout);(R/(n+'.stderr')).write_text(p.stderr);return p
p=run('npu-info',['npu-smi','info']);q=run('npu-list',['npu-smi','info','-l']);h=run('npu-help',['npu-smi','info','-h'])
code="import json,sys,importlib.metadata as m;import torch,torch_npu;print(json.dumps({'python':sys.version.split()[0],'executable':sys.executable,'torch':torch.__version__,'torch_npu':torch_npu.__version__,'npu_initialized':torch.npu.is_initialized(),'build_packages':{x:m.version(x) for x in ['pip','setuptools','wheel','pybind11']}}))"
py='/home/test_d_c_tyf/DeepEP-LL/.venv-ll-rdma/bin/python';cmd='source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\nexec '+__import__('shlex').join([py,'-c',code]);z=run('loaded-python',['bash','--noprofile','--norc','-c',cmd])
occ=json.loads((R/'occupancy.stdout').read_text());healthy={str(i):(R/('health-'+str(i)+'.stdout')).read_text() for i in [8,9,10,12,13,14,15]}
obj={'status':'ENV_DIAGNOSED','npu_info_exit':p.returncode,'npu_list_exit':q.returncode,'npu_list':q.stdout[:1100],'device_nodes':[x.name for x in pathlib.Path('/dev').glob('davinci*')],'loaded_python_exit':z.returncode,'loaded_python':z.stdout.strip()[-900:] if z.returncode==0 else z.stderr[-700:],'health_selected':{k:'; '.join(x.strip() for x in v.splitlines() if any(w in x for w in ['Health','Error Code','Error Information']))[:180] for k,v in healthy.items()},'no_npu_launch':True,'no_compile':True};(R/'environment-diagnosis.json').write_text(json.dumps(obj,indent=2));print(json.dumps(obj,separators=(',',':')))
