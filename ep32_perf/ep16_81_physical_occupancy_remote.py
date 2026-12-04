import pathlib,json,subprocess,re,datetime,concurrent.futures,shlex
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-v1');started=datetime.datetime.now(datetime.timezone.utc).isoformat();D=R/('physical-occupancy-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'));D.mkdir(exist_ok=False)
old=R/'occupancy-20261204T093424Z/runtime-logical-mapping.json';previous=json.loads(old.read_text());prior=json.loads(previous['stdout'].splitlines()[-1]);oldcodes={str(x.get('map_exit')) for x in prior.get('logical_mapping',[])}
def run(name,args,timeout=20):
 try:
  p=subprocess.run(args,capture_output=True,text=True,timeout=timeout);z={'exit':p.returncode,'stdout':p.stdout,'stderr':p.stderr}
 except subprocess.TimeoutExpired:z={'exit':None,'stdout':'','stderr':'timeout'}
 (D/(name+'.json')).write_text(json.dumps(z));return z
m=run('mapping',['npu-smi','info','-m']);maps=[]
for line in m['stdout'].splitlines():
 a=line.split()
 if len(a)>=5 and all(x.isdigit() for x in a[:4]):maps.append({'board':int(a[0]),'slot':int(a[1]),'chip':int(a[2]),'physical':int(a[3])})
def probe(row):
 args=['npu-smi','info','-t','proc-mem','-i',str(row['board'])]
 if row['chip']:args+=['-c',str(row['chip'])]
 x=run('board-'+str(row['board'])+'-chip-'+str(row['chip']),args,10);text=x['stdout'];out={**row,'state':'unknown','query_exit':x['exit'],'processes':[],'error':None}
 if x['exit']!=0:out['error']=(x['stderr'] or text).strip()[-150:];return out
 chunks=re.split(r'(?=Process id\s*:)',text,flags=re.I)
 for c in chunks:
  p=re.search(r'Process id\s*:\s*(\d+)',c,re.I)
  if p:
   mem=re.search(r'(?:Process memory usage|Process memory|Memory usage|Memory)\s*(?:\([^)]*\))?\s*:\s*([^\n]+)',c,re.I);out['processes'].append({'pid':int(p[1]),'memory':mem[1].strip() if mem else None,'memory_field':mem[0].split(':')[0].strip() if mem else None})
 if out['processes']:out['state']='busy'
 elif re.search(r'NPU ID\s*:\s*'+str(row['board'])+r'(?:\s|$)',text):out['state']='idle'
 else:out['error']='unrecognized proc-mem output'
 return out
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:physical=list(pool.map(probe,maps))
# Re-check the mapping API with the installed ACL initialization boundary explicit.
query=r'''
import ctypes,json
base='/usr/local/Ascend/cann-9.3.0/lib64/';a=ctypes.CDLL(base+'libascendcl.so');r=ctypes.CDLL(base+'libruntime.so');a.aclInit.argtypes=[ctypes.c_char_p];init=a.aclInit(None);f=r.rtGetDevicePhyIdByIndex;f.argtypes=[ctypes.c_uint32,ctypes.POINTER(ctypes.c_uint32)];f.restype=ctypes.c_int32;rows=[]
for i in range(16):
 v=ctypes.c_uint32(0xffffffff);rc=f(i,ctypes.byref(v));rows.append({'logical':i,'map_exit':rc,'physical':v.value if rc==0 else None})
print(json.dumps({'aclInit_exit':init,'logical_mapping':rows,'aclFinalize_exit':a.aclFinalize() if init==0 else None}))
'''
cmd='source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nexec '+shlex.join(['/usr/bin/python3','-c',query]);q=run('initialized-runtime-mapping',['bash','--noprofile','--norc','-c',cmd],60);new=json.loads(q['stdout'].splitlines()[-1]) if q['exit']==0 else {'error':q['stderr'][-400:]}
logic=[]
for x in new.get('logical_mapping',[]):
 match=[p for p in physical if p['physical']==x['physical']];logic.append({**x,'state':match[0]['state'] if len(match)==1 else 'unknown','board':match[0]['board'] if len(match)==1 else None,'chip':match[0]['chip'] if len(match)==1 else None})
o={'host':'90.90.93.81','sample_UTC':started,'previous_mapping_api':'rtGetDevicePhyIdByIndex','previous_return_codes':sorted(oldcodes),'installed_mapping_prototype':prior.get('mapping_prototype'),'initialized_mapping':new,'physical_occupancy':physical,'logical_join':logic,'full_mapping_rows':len(maps),'raw_mapping_bytes':len(m['stdout'].encode()),'mapping_truncated':False,'no_kernel_launch':True};(D/'report.json').write_text(json.dumps(o,indent=2))
compact={'host':o['host'],'sample_UTC':started,'old_mapping_return_codes':sorted(oldcodes),'mapping_prototype':prior.get('mapping_prototype'),'aclInit_exit':new.get('aclInit_exit'),'aclFinalize_exit':new.get('aclFinalize_exit'),'physical_occupancy':physical,'logical_map_columns':['logical','map_exit','physical','board','chip','state'],'logical_map':[[x.get(k) for k in ['logical','map_exit','physical','board','chip','state']] for x in logic],'mapping_error':new.get('error'),'evidence_directory':str(D),'no_kernel_launch':True};t=json.dumps(compact,separators=(',',':'));assert len(t.encode())<3950;print(t)
