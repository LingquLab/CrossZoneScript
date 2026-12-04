import pathlib,json,subprocess,datetime,concurrent.futures,re,shlex,os
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-v1');stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ');D=R/('occupancy-'+stamp);D.mkdir(exist_ok=False)
started=datetime.datetime.now(datetime.timezone.utc).isoformat()
def run(name,args,timeout=20):
 try:
  p=subprocess.run(args,capture_output=True,text=True,timeout=timeout);o={'exit':p.returncode,'stdout':p.stdout,'stderr':p.stderr}
 except subprocess.TimeoutExpired:o={'exit':None,'stdout':'','stderr':'query timeout'}
 (D/(name+'.json')).write_text(json.dumps(o));return o
m=run('mapping',['npu-smi','info','-m']);raw=m['stdout'];maps=[]
for line in raw.splitlines():
 a=line.split()
 if len(a)>=5 and all(x.isdigit() for x in a[:4]):maps.append({'board':int(a[0]),'slot':int(a[1]),'chip':int(a[2]),'physical':int(a[3])})
# Verify the prototype from installed headers; do not guess logical->physical identity.
query=r'''
import pathlib,re,ctypes,json
root=pathlib.Path('/usr/local/Ascend/cann-9.3.0');decl=[]
for folder in [root/'include/runtime',root/'x86_64-linux/include/runtime']:
 if folder.exists():
  for p in folder.glob('*.h'):
   text=p.read_text(errors='replace')
   for m in re.finditer(r'rtGetDevicePhyIdByIndex\s*\([^;]+;',text,re.S):decl.append({'path':str(p),'declaration':m[0]})
lib=ctypes.CDLL(str(root/'lib64/libruntime.so'));acl=ctypes.CDLL(str(root/'lib64/libascendcl.so'));count=ctypes.c_int32();acl.aclrtGetDeviceCount.argtypes=[ctypes.POINTER(ctypes.c_int32)];rc=acl.aclrtGetDeviceCount(ctypes.byref(count));rows=[]
if decl:
 proto=decl[0]['declaration'];assert re.search(r'(?:u?int32_t|int)\s+\w+\s*,\s*(?:u?int32_t|int)\s*\*',proto),proto
 f=lib.rtGetDevicePhyIdByIndex;f.argtypes=[ctypes.c_uint32,ctypes.POINTER(ctypes.c_uint32)];f.restype=ctypes.c_int32
 for logical in range(16):
  value=ctypes.c_uint32(0xffffffff);err=f(logical,ctypes.byref(value));rows.append({'logical':logical,'map_exit':err,'physical':value.value if err==0 else None})
else:rows=[{'logical':i,'map_exit':None,'physical':None,'error':'mapping API prototype unavailable'} for i in range(16)]
print(json.dumps({'acl_count_exit':rc,'acl_logical_count':count.value,'mapping_prototype':decl[:1],'logical_mapping':rows,'visible':{k:__import__('os').environ.get(k) for k in ['ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID']}}))
'''
cmd='source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nexec '+shlex.join(['/usr/bin/python3','-c',query]);q=run('runtime-logical-mapping',['bash','--noprofile','--norc','-c',cmd],60)
try:runtime=json.loads(q['stdout'].splitlines()[-1]) if q['exit']==0 else {'error':q['stderr'][-500:]}
except (ValueError,IndexError):runtime={'error':'runtime mapping output not parseable'}
rows=[]
for i in range(16):
 x=next((x for x in runtime.get('logical_mapping',[]) if x['logical']==i),{'logical':i,'map_exit':None,'physical':None});r={**x,'board':None,'chip':None,'state':'unknown','processes':[],'query_exit':None,'error':None};match=[x for x in maps if x['physical']==r['physical']]
 if r['map_exit']!=0:r['error']='runtime logical->physical mapping failed'
 elif len(match)!=1:r['error']='physical ID missing/ambiguous in complete npu-smi mapping'
 else:r.update(board=match[0]['board'],chip=match[0]['chip'])
 rows.append(r)
def probe(r):
 if r['error']:return r
 # Chip0 is explicit in this installation's mapping. Nonzero chip requires supported -c selector.
 args=['npu-smi','info','-t','proc-mem','-i',str(r['board'])]
 if r['chip']!=0:args+=['-c',str(r['chip'])]
 p=run('logical-'+str(r['logical'])+'-proc-mem',args,10);r['query_exit']=p['exit']
 if p['exit']!=0:r['error']='proc-mem query failed: '+p['stderr'].strip()[:120];return r
 text=p['stdout'];ids=re.findall(r'Process id\s*:\s*(\d+)',text,re.I)
 if ids:
  chunks=re.split(r'(?=Process id\s*:)',text,flags=re.I)
  for c in chunks:
   pid=re.search(r'Process id\s*:\s*(\d+)',c,re.I)
   if pid:
    mem=re.search(r'(?:Process memory|HBM memory usage|Memory usage|Memory)\s*(?:\([^)]*\))?\s*:\s*([^\n]+)',c,re.I);r['processes'].append({'pid':int(pid[1]),'memory':mem[1].strip() if mem else None})
  r['state']='busy'
 elif re.search(r'NPU ID\s*:\s*'+str(r['board'])+r'(?:\s|$)',text):r['state']='idle'
 else:r['error']='unrecognized proc-mem output, not treated as idle'
 return r
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(probe,rows))
end=datetime.datetime.now(datetime.timezone.utc).isoformat();out={'host':'90.90.93.81','sample_started_UTC':started,'sample_finished_UTC':end,'acl_logical_count':runtime.get('acl_logical_count'),'runtime_mapping_exit':q['exit'],'runtime_mapping_error':runtime.get('error'),'physical_mapping_rows':len(maps),'mapping_stdout_bytes':len(raw.encode()),'mapping_stdout_lines':len(raw.splitlines()),'mapping_output_truncated':False,'visible_environment':runtime.get('visible'),'rows':rows,'safe_to_use_all16':len(rows)==16 and all(x['state']=='idle' for x in rows),'evidence_directory':str(D),'read_only_no_kernel':True};(D/'report.json').write_text(json.dumps(out,indent=2))
# Detailed diagnostics stay green; compact16-row transport always retains unknown causes.
compact={'host':out['host'],'sample_UTC':started,'acl_logical_count':out['acl_logical_count'],'physical_mapping_rows':len(maps),'mapping_output_truncated':False,'runtime_mapping_error':out['runtime_mapping_error'],'columns':['logical','physical','board','chip','state','query_exit','processes','error'],'rows':[[r[k] for k in ['logical','physical','board','chip','state','query_exit','processes','error']] for r in rows],'safe_to_use_all16':out['safe_to_use_all16'],'evidence_directory':str(D),'no_kernel_launch':True};t=json.dumps(compact,separators=(',',':'));assert len(t.encode())<3950;print(t)
