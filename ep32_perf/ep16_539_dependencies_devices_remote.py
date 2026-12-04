import pathlib,json,subprocess,shlex
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-v1');log=(R/'native-wheel.log').read_text(errors='replace').splitlines();errors=[]
for i,l in enumerate(log):
 if 'CMake Error at cmake/DeepJIT.cmake:13' in l:errors=log[i:i+8];break
pins={'deep_jit':'65f513952b8771408a19202f65e36398522db6db','fmt':'40626af88bd7df9a5fb80be7b25ac85b122d6c21'};seeds=[]
for root in ['/root/deepep-build-validation/baseline807-host81-6473-v1/source','/root/deepep-build-validation/roce730-pair6473-v1/source','/home/test_d_c_tyf/DeepEP-LL']:
 for name,pin in pins.items():
  p=pathlib.Path(root)/'third-party'/name
  if not p.exists():continue
  vals={}
  for key,args in [('top',['rev-parse','--show-toplevel']),('head',['rev-parse','HEAD']),('dirty',['status','--porcelain','--untracked-files=normal'])]:
   z=subprocess.run(['git','-C',str(p),*args],capture_output=True,text=True,timeout=20);vals[key]=z.stdout.strip() if z.returncode==0 else 'GIT_QUERY_FAILED'
  seeds.append({'name':name,'path':str(p),'expected_pin':pin,'own_repository':vals['top']==str(p),'head':vals['head'],'dirty':vals['dirty'][:150],'headers_exist':(p/('include/deep_jit' if name=='deep_jit' else 'include/fmt/format.h')).exists()})
code="""import os,json,ctypes
visible={k:os.environ.get(k) for k in ['ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID']}
os.environ['TORCH_DEVICE_BACKEND_AUTOLOAD']='0'
import torch,torch_npu
before=torch.npu.is_initialized();count=torch.npu.device_count();after=torch.npu.is_initialized()
lib=ctypes.CDLL('/usr/local/Ascend/cann-9.3.0/lib64/libascendcl.so');v=ctypes.c_int32();lib.aclrtGetDeviceCount.argtypes=[ctypes.POINTER(ctypes.c_int32)];rc=lib.aclrtGetDeviceCount(ctypes.byref(v))
print(json.dumps({'visible_environment':visible,'torch_logical_count':count,'torch_initialized_before':before,'torch_initialized_after':after,'acl_count_exit':rc,'acl_device_count':v.value,'python':__import__('sys').executable}))
"""
py='/home/test_d_c_tyf/DeepEP-LL/.venv-ll-rdma/bin/python';cmd='source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nexec '+shlex.join([py,'-c',code]);z=subprocess.run(['bash','--noprofile','--norc','-c',cmd],capture_output=True,text=True,timeout=90);(R/'logical-device-count.stdout').write_text(z.stdout);(R/'logical-device-count.stderr').write_text(z.stderr)
helpfile=pathlib.Path('/root/deepep-build-validation/ep16-341e617c46f8-v1/npu-help.stdout');helptext=helpfile.read_text(errors='replace') if helpfile.exists() else '';mapping_help=[x.strip() for x in helptext.splitlines() if any(k in x.lower() for k in ['map','chip','logical','physical'])][:12]
o={'native_wheel_first_error':errors,'dependency_seeds':seeds,'logical_count_probe_exit':z.returncode,'logical_counts':json.loads(z.stdout.splitlines()[-1]) if z.returncode==0 else {'error':z.stderr[-500:]},'npu_mapping_help':mapping_help,'no_kernel_launch':True};(R/'dependency-and-logical-device-evidence.json').write_text(json.dumps(o,indent=2));t=json.dumps(o,separators=(',',':'));assert len(t.encode())<3950;print(t)
