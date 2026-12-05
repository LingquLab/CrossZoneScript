import pathlib,subprocess,json,datetime,concurrent.futures,re,hashlib,os,shlex
D=pathlib.Path('/root/deepep-build-validation')/('polish-noprof-current-preflight-'+HOST.rsplit('.',1)[-1]+'-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'));D.mkdir(parents=True,exist_ok=False)
def run(name,args,timeout=30):
 try:
  p=subprocess.run(args,capture_output=True,text=True,timeout=timeout);v=dict(exit=p.returncode,stdout=p.stdout,stderr=p.stderr)
 except Exception as e:v=dict(exit=None,stdout='',stderr=type(e).__name__+': '+str(e)[:200])
 (D/(name+'.json')).write_text(json.dumps(v));return v
mapping=run('npu-mapping',['npu-smi','info','-m']);physical=[]
for line in mapping['stdout'].splitlines():
 a=line.split()
 if len(a)>=5 and all(x.isdigit() for x in a[:4]):physical.append(dict(board=int(a[0]),slot=int(a[1]),chip=int(a[2]),physical=int(a[3])))
def probe(row):
 args=['npu-smi','info','-t','proc-mem','-i',str(row['board'])]+(['-c',str(row['chip'])] if row['chip'] else []);v=run('proc-'+str(row['board'])+'-'+str(row['chip']),args,15);t=v['stdout'];state='unknown'
 if v['exit']==0 and not re.search(r'error|fail|invalid|not support',t+v['stderr'],re.I):
  if re.search(r'Process id\s*:\s*\d+',t,re.I):state='busy'
  elif re.search(r'NPU ID\s*:',t) and (re.search(r'process',t,re.I) or re.search(r'Chip ID\s*:',t)):state='idle'
 h=run('health-'+str(row['board'])+'-'+str(row['chip']),['npu-smi','info','-t','health','-i',str(row['board'])]+(['-c',str(row['chip'])] if row['chip'] else []),15)
 return dict(**row,state=state,proc_exit=v['exit'],health_ok=h['exit']==0 and bool(re.search(r'Health Status\s*:\s*OK',h['stdout'])),health_exit=h['exit'])
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:occupancy=list(pool.map(probe,physical))
roots=[pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0'),pathlib.Path('/usr/local/Ascend/cann-9.3.0')];cann=next((p for p in roots if (p/'set_env.sh').is_file()),None)
version={}
if cann:
 for rel in ['compiler/version.info','version.info','ascend_toolkit_install.info']:
  p=cann/rel
  if p.is_file():version[rel]=p.read_text(errors='replace')[:1500]
query="""import ctypes,json
from pathlib import Path
root=Path(CANN)
def lib(name):
 for p in [root/'lib64'/name,root/'x86_64-linux/lib64'/name]:
  if p.exists():return ctypes.CDLL(str(p))
 raise FileNotFoundError(name)
a=lib('libascendcl.so');r=lib('libruntime.so');a.aclInit.argtypes=[ctypes.c_char_p];init=a.aclInit(None);n=ctypes.c_uint32();count_rc=a.aclrtGetDeviceCount(ctypes.byref(n));rows=[]
f=r.rtGetDevicePhyIdByIndex;f.argtypes=[ctypes.c_uint32,ctypes.POINTER(ctypes.c_uint32)];f.restype=ctypes.c_int32
a.aclrtGetDeviceInfo.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.POINTER(ctypes.c_int64)]
for i in range(min(n.value,32)):
 p=ctypes.c_uint32(0xffffffff);rc=f(i,ctypes.byref(p));v=ctypes.c_int64(-1);vr=a.aclrtGetDeviceInfo(i,201,ctypes.byref(v));rows.append(dict(logical=i,map_exit=rc,physical=p.value if rc==0 else None,vector_query_exit=vr,vector_cores=v.value if vr==0 else None))
print(json.dumps(dict(aclInit_exit=init,count_exit=count_rc,logical_count=n.value,logical_mapping=rows,aclFinalize_exit=a.aclFinalize() if init==0 else None)))
"""
logical={}
if cann:
 v=run('runtime-readonly-mapping',['bash','--noprofile','--norc','-c','source '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null\nexec '+shlex.join(['/usr/bin/python3','-c','CANN='+repr(str(cann))+'\n'+query])],90)
 try:logical=json.loads(v['stdout'].splitlines()[-1])
 except Exception:logical=dict(error='Runtime mapping query failed',exit=v['exit'],detail=v['stderr'][-400:])
joined=[]
for row in logical.get('logical_mapping',[]):
 matches=[p for p in occupancy if p['physical']==row['physical']]
 joined.append(dict(**row,board=matches[0]['board'] if len(matches)==1 else None,chip=matches[0]['chip'] if len(matches)==1 else None,state=matches[0]['state'] if len(matches)==1 else 'unknown',health_ok=matches[0]['health_ok'] if len(matches)==1 else False))
sdks=[]
base=pathlib.Path('/root/deepep-build-validation')
manifests=[base/'frozen-A-sdk-host188-v1/shmem/deepep-sdk.json']+list(base.glob('*/source/third-party/shmem/install/shmem/deepep-sdk.json'))
for manifest in manifests:
 if not manifest.is_file():continue
 try:
  data=json.loads(manifest.read_text());digest=hashlib.sha256(manifest.read_bytes()).hexdigest()
  libs={n:hashlib.sha256((manifest.parent/'lib'/n).read_bytes()).hexdigest() for n in ['libshmem.so','libshmem_utils.so','aclshmem_bootstrap_config_store.so','aclshmem_bootstrap_uid.so']}
  sdks.append(dict(root=str(manifest.parent),manifest_sha256=digest,build=data.get('build'),runtime_hashes=libs,original_A_manifest_match=digest=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'))
 except (OSError,ValueError,KeyError):pass
 if len(sdks)>=5:break
owned=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdigit() or int(p.name)==os.getpid():continue
 try:
  argv=(p/'cmdline').read_bytes().split(b'\0');cmd=b' '.join(argv).decode(errors='replace');exe=pathlib.Path(argv[0].decode(errors='replace')).name if argv else ''
  if 'test_ep_low_latency.py' in cmd or 'zero_polish' in cmd or 'polish_noprof' in cmd or exe in ['bisheng','ccec','ninja','cmake','make']:owned.append(int(p.name))
 except OSError:pass
deps=[]
for py in ['/root/ep8flow/bin/python','/usr/bin/python3']:
 if not pathlib.Path(py).exists():continue
 code="import sys,json,platform,sysconfig;import torch;import torch_npu;print(json.dumps(dict(python=sys.version.split()[0],machine=platform.machine(),soabi=sysconfig.get_config_var('SOABI'),torch=torch.__version__,torch_npu=torch_npu.__version__,npu_initialized=torch.npu.is_initialized())))"
 env=dict(os.environ,TORCH_DEVICE_BACKEND_AUTOLOAD='0')
 if cann:
  v=run('deps-'+pathlib.Path(py).parent.parent.name,['bash','--noprofile','--norc','-c','source '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\nexec '+shlex.join([py,'-c',code])],60)
 else:v=run('deps-'+pathlib.Path(py).parent.parent.name,[py,'-c',code],60)
 try:detail=json.loads(v['stdout'].splitlines()[-1])
 except Exception:detail={'error':v['stderr'][-350:]}
 deps.append(dict(executable=py,exit=v['exit'],detail=detail))
wheel_identity='6d3b3eec51719bf6bb195fb6d88b8f6ddf117bfdf7b0e4057867c1a022a0f1e3'
local_wheels=[]
for p in base.glob('ep16-2x8p-468f7ad*/wheels/*.whl'):local_wheels.append(dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
driver={}
for path in ['/usr/local/Ascend/driver/version.info','/etc/ascend_install.info']:
 p=pathlib.Path(path)
 if p.is_file():driver[path]=p.read_text(errors='replace')[:1200]
ready=logical.get('logical_count')==16 and len(joined)==16 and len({r['physical'] for r in joined})==16 and all(r['map_exit']==0 and r['vector_query_exit']==0 and r['vector_cores']==56 and r['state']=='idle' and r['health_ok'] for r in joined)
result=dict(host=HOST,status='READ_ONLY_PREFLIGHT',observed_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),evidence=str(D),read_only=True,no_setdevice_no_kernel_no_reset=True,cpu_affinity=list(sorted(os.sched_getaffinity(0))),cann_root=str(cann) if cann else None,cann_version=version,driver=driver,physical_count=len(physical),runtime=logical,logical_join=joined,device_admission=ready,sdk_candidates=sdks,owned_or_conflicting_pids=owned,dependencies=deps,local_polish_wheels=local_wheels,required_wheel_sha256=wheel_identity,compatibility='Device admission is separate from SDK/Python/wheel compatibility; no kernel or setDevice performed; private installation not yet authorized by this script')
(D/'report.json').write_text(json.dumps(result,indent=2));result['cpu_affinity']=dict(count=len(result['cpu_affinity']),last4=result['cpu_affinity'][-4:]);print(json.dumps(result,separators=(',',':')))
