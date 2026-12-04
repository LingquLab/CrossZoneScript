import pathlib,subprocess,json,datetime,concurrent.futures,shlex,re,os,shutil
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-v1');D=R/('unmapped-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'));D.mkdir(exist_ok=False)
def run(name,args,timeout=30):
 try:
  p=subprocess.run(args,capture_output=True,text=True,timeout=timeout);x={'exit':p.returncode,'stdout':p.stdout,'stderr':p.stderr}
 except subprocess.TimeoutExpired:x={'exit':None,'stdout':'','stderr':'timeout'}
 (D/(name+'.json')).write_text(json.dumps(x));return x
# -p is the installed npu-smi physical-chip selector; query a known chip as control first.
control=run('phy8-selector-control',['npu-smi','info','-t','proc-mem','-p','8'],10)
def one(i):
 p=run('phy'+str(i),['npu-smi','info','-t','proc-mem','-p',str(i)],10);text=p['stdout']+'\n'+p['stderr'];error=[x.strip() for x in text.splitlines() if re.search(r'error|fail|invalid|not support|permission|exist|parameter',x,re.I)]
 return {'logical':i,'runtime_physical':i,'query':'proc-mem physical selector','exit':p['exit'],'error_lines':error[:2],'stdout_tail':p['stdout'].strip()[-180:] if not error else None}
with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:rows=list(pool.map(one,[0,1,2,3,4,5,6,7,11]))
query=r'''
import ctypes,json
l=ctypes.CDLL('/usr/local/Ascend/cann-9.3.0/lib64/libascendcl.so');l.aclInit.argtypes=[ctypes.c_char_p];init=l.aclInit(None);l.aclrtGetDeviceInfo.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.POINTER(ctypes.c_int64)];a=[]
for i in range(16):
 v=ctypes.c_int64(-1);rc=l.aclrtGetDeviceInfo(i,201,ctypes.byref(v));a.append({'logical':i,'vector_core_query_exit':rc,'vector_cores':v.value if rc==0 else None})
print(json.dumps({'init_exit':init,'devices':a,'finalize_exit':l.aclFinalize() if init==0 else None}))
'''
cmd='source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nexec '+shlex.join(['/usr/bin/python3','-c',query]);p=run('logical-vector-capability',['bash','--noprofile','--norc','-c',cmd],60);cap=json.loads(p['stdout'].splitlines()[-1]) if p['exit']==0 else {'error':p['stderr'][-300:]}
o={'host':'90.90.93.81','sample_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'uid':os.geteuid(),'npu_smi_path':shutil.which('npu-smi'),'npu_smi_realpath':str(pathlib.Path(shutil.which('npu-smi')).resolve()),'physical_selector_control_exit':control['exit'],'physical_selector_control_text':control['stdout'].strip()[-200:],'unmapped_physical_queries':rows,'logical_capabilities':cap,'no_kernel_launch':True};(D/'report.json').write_text(json.dumps(o,indent=2));compact={'host':o['host'],'sample_UTC':o['sample_UTC'],'uid':o['uid'],'npu_smi_realpath':o['npu_smi_realpath'],'physical_selector_control_exit':control['exit'],'control_text':o['physical_selector_control_text'],'unmapped_columns':['logical','query_exit','error_or_output'],'unmapped':[[x['logical'],x['exit'],'; '.join(x['error_lines'])[:220] if x['error_lines'] else x['stdout_tail']] for x in rows],'ACL_init_exit':cap.get('init_exit'),'logical_capability_columns':['logical','query_exit','vector_cores'],'logical_capabilities':[[x['logical'],x['vector_core_query_exit'],x['vector_cores']] for x in cap.get('devices',[])],'capability_error':cap.get('error'),'evidence_directory':str(D),'no_kernel_launch':True};t=json.dumps(compact,separators=(',',':'));assert len(t.encode())<3950;print(t)
