import pathlib,subprocess,json,datetime,re,shlex,hashlib,platform,os
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5abd8cb157e1-host79-v1');R.mkdir(parents=True,exist_ok=True);D=R/'preflight';D.mkdir(exist_ok=False)
def run(name,args,timeout=30):
 try:p=subprocess.run(args,capture_output=True,text=True,timeout=timeout);x={'exit':p.returncode,'stdout':p.stdout,'stderr':p.stderr}
 except subprocess.TimeoutExpired:x={'exit':None,'stdout':'','stderr':'timeout'}
 (D/(name+'.json')).write_text(json.dumps(x));return x
mapping=run('mapping',['npu-smi','info','-m']);help=run('help',['npu-smi','info','-h']);maps=[]
for line in mapping['stdout'].splitlines():
 a=line.split()
 if len(a)>=5 and all(x.isdigit() for x in a[:4]):maps.append({'board':int(a[0]),'chip':int(a[2]),'physical':int(a[3])})
# Skill checker queries the board selector confirmed by -m, not an assumed logical ID.
checker=R/'check_npu_status.py';checker.write_text(CHECKER_SOURCE);envlist=R/'env_list.json';envlist.write_text(json.dumps({'version':1,'environments':[{'name':'host79-mapped-boards','ssh':'local','devices':sorted({x['board'] for x in maps})}]}));occ=run('occupancy',['/usr/bin/python3',str(checker),str(envlist)],120) if maps else {'exit':3,'stdout':'{}','stderr':'no board mapping'};occupancy=json.loads(occ['stdout']) if occ['exit'] in [0,1,3] else {}
health=[]
for x in maps:
 p=run('health-'+str(x['board']),['npu-smi','info','-t','health','-i',str(x['board'])],10);lines=[z.strip() for z in p['stdout'].splitlines() if any(k in z for k in ['Health Status','Error Code','Error Information'])];health.append({'board':x['board'],'chip':x['chip'],'exit':p['exit'],'summary':'; '.join(lines)[:160]})
roots=[p for p in pathlib.Path('/usr/local/Ascend').glob('cann*') if (p/'set_env.sh').exists()]
info=pathlib.Path('/etc/Ascend/ascend_cann_install.info')
if info.is_file():
 for line in info.read_text(errors='replace').splitlines():
  if line.startswith('Toolkit_InstallPath='):
   p=pathlib.Path(line.split('=',1)[1].strip().strip('"'))
   if (p/'set_env.sh').is_file():roots.append(p)
roots=list({p.resolve() for p in roots});roots=sorted(roots,key=lambda p:('Version=9.3.' not in (p/'compiler/version.info').read_text() if (p/'compiler/version.info').is_file() else True,str(p)));cann=roots[0] if roots else None
sdk=pathlib.Path('/root/deepep-validation-6473-newpair-v1/source/third-party/shmem/install/shmem');py=pathlib.Path('/root/ep8flow/bin/python')
probe=r'''
import sys,os,json,ctypes,platform,importlib.metadata as m
os.environ['TORCH_DEVICE_BACKEND_AUTOLOAD']='0'
import torch,torch_npu
base=os.environ['ASCEND_HOME_PATH'];a=ctypes.CDLL(base+'/lib64/libascendcl.so');a.aclInit.argtypes=[ctypes.c_char_p];init=a.aclInit(None);v=ctypes.c_int32();a.aclrtGetDeviceCount(ctypes.byref(v));r=ctypes.CDLL(base+'/lib64/libruntime.so');f=r.rtGetDevicePhyIdByIndex;f.argtypes=[ctypes.c_uint32,ctypes.POINTER(ctypes.c_uint32)];rows=[]
for i in range(v.value):
 p=ctypes.c_uint32();rc=f(i,ctypes.byref(p));rows.append([i,rc,p.value if rc==0 else None])
print(json.dumps({'python':sys.version.split()[0],'executable':sys.executable,'platform':platform.machine(),'torch':torch.__version__,'torch_npu':torch_npu.__version__,'torch_logical_count':torch.npu.device_count(),'ACL_init_exit':init,'ACL_logical_count':v.value,'logical_map':rows,'visible':{k:os.environ.get(k) for k in ['ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID']},'build_packages':{k:m.version(k) for k in ['pip','setuptools','wheel','pybind11']},'finalize_exit':a.aclFinalize() if init==0 else None}))
'''
framework={}
if cann and py.exists():
 cmd='source '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null\nexport ASCEND_HOME_PATH='+shlex.quote(str(cann))+'\nexec '+shlex.join([str(py),'-c',probe]);z=run('framework',['bash','--noprofile','--norc','-c',cmd],90);framework=json.loads(z['stdout'].splitlines()[-1]) if z['exit']==0 else {'error':z['stderr'][-500:],'exit':z['exit']}
meta=json.loads((sdk/'deepep-sdk.json').read_text()) if (sdk/'deepep-sdk.json').exists() else {};sdkok=bool(meta)
for name,h in meta.get('sha256',{}).items():
 p=sdk/name
 if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=h:sdkok=False
sources=[]
for name in ['deep_jit','fmt']:
 p=sdk.parents[2]/name
 if p.exists():
  top=run(name+'-git-top',['git','-C',str(p),'rev-parse','--show-toplevel']);head=run(name+'-git-head',['git','-C',str(p),'rev-parse','HEAD']);sources.append({'name':name,'path':str(p),'own_repository':top['stdout'].strip()==str(p),'head':head['stdout'].strip(),'headers':(p/'include').exists()})
info=run('npu-info',['npu-smi','info']);version=run('npu-version',['npu-smi','-v']);topo=run('npu-topo',['npu-smi','info','-t','topo'],20)
files=[cann/'compiler/version.info',cann/'version.info',pathlib.Path('/usr/local/Ascend/driver/version.info')] if cann else [];versions={str(p):p.read_text(errors='replace')[:500] for p in files if p.exists()}
o={'host':'90.90.93.79','sample_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'uid':os.geteuid(),'platform':platform.machine(),'root':str(R),'mapping':maps,'occupancy_exit':occ['exit'],'safe_to_use_mapped':occupancy.get('safe_to_use',False),'health':health,'cann':str(cann) if cann else None,'versions':versions,'framework':framework,'SDK':{'path':str(sdk),'exists':bool(meta),'revision':meta.get('revision'),'build':meta.get('build'),'hashes_verified':sdkok},'dependency_sources':sources,'topology_query_exit':topo['exit'],'installed_cann_roots':[str(p) for p in roots],'no_kernel_launch':True};(R/'preflight-result.json').write_text(json.dumps(o,indent=2))
compact={'host':o['host'],'sample_UTC':o['sample_UTC'],'root':str(R),'uid':o['uid'],'cann':o['cann'],'installed_cann_roots':o['installed_cann_roots'],'mapping_rows':len(maps),'physical_ids':[x['physical'] for x in maps],'occupancy_exit':occ['exit'],'safe_to_use_mapped':o['safe_to_use_mapped'],'health_counts':{'query_failed':sum(x['exit']!=0 for x in health),'non_OK':[x for x in health if 'Health Status' not in x['summary'] or not re.search(r'Health Status\s*:\s*OK',x['summary'])]},'framework':framework,'SDK':o['SDK'],'dependency_sources':sources,'topology_query_exit':topo['exit'],'no_kernel_launch':True};t=json.dumps(compact,separators=(',',':'));assert len(t.encode())<3950;print(t)
