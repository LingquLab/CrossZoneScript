import pathlib,os,re,json,datetime,subprocess
R=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0'); roots=[R/'x86_64-linux/include',R/'include',pathlib.Path('/usr/local/Ascend/driver/include')];pat=re.compile(r'(?i)(?:aclrt|rt)(?:Ipc\w*|\w*(?:Shareable|ExportKey|ImportKey|MemoryName|MemoryInfo)\w*)')
header_hits=[];seen=set();n=0
for root in roots:
 for folder,dirs,files in os.walk(root,followlinks=False):
  n+=1;assert n<6000
  for name in files:
   if not name.endswith(('.h','.hpp')):continue
   p=pathlib.Path(folder)/name
   if p.resolve() in seen:continue
   seen.add(p.resolve())
   try:lines=p.read_text(errors='replace').splitlines()
   except OSError:continue
   hits=[{'line':i+1,'text':line[:240]} for i,line in enumerate(lines) if pat.search(line)]
   if hits:header_hits.append({'path':str(p),'hits':hits})
python_hits=[];root=pathlib.Path('/root/ep8flow/lib/python3.11/site-packages')
for base in [root/'torch_npu',root/'torch/multiprocessing']:
 for folder,dirs,files in os.walk(base):
  for name in files:
   if not name.endswith(('.py','.h','.hpp')):continue
   p=pathlib.Path(folder)/name;lines=p.read_text(errors='replace').splitlines();hits=[{'line':i+1,'text':line[:200]} for i,line in enumerate(lines) if re.search(r'_share_npu_|_new_shared_npu|Ipc|IPC|share.*handle',line)]
   if hits:python_hits.append({'path':str(p),'hits':hits[:12]})
state=[]
for stage,pin in [('Scales','92a2ad824c3b2b6e08cd44f595cf5f13b1ab31db')]:
 root=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-'+pin[:12]+'-host79-v1');p=root/'dispatch-state.json';s=json.loads(p.read_text()) if p.exists() else {};state.append({'stage':stage,'status':s.get('status','NOT_STARTED'),'runs':[{k:v for k,v in row.items() if k in ['status','B','exit','post_idle','error','statistics']} for row in s.get('runs',[])]})
# Topology is a management query only; never initialize contexts or probe peer access.
p=subprocess.run(['npu-smi','info','-t','topo'],capture_output=True,text=True,timeout=20)
result={'sample_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'headers':header_hits,'python':python_hits,'queue':state,'topology':{'exit':p.returncode,'text':(p.stdout+p.stderr)[:12000]},'read_only':True,'no_ipc_call_or_device_launch':True}
D=pathlib.Path('/root/deepep-build-validation/ep16-host79-ipc-readonly-v1');D.mkdir(exist_ok=True);(D/'inventory.json').write_text(json.dumps(result,indent=2))
brief={'sample_UTC':result['sample_UTC'],'headers':[{'path':x['path'],'hits':x['hits'][:8]} for x in header_hits[:4]],'python':[{'path':x['path'],'hits':x['hits'][:4]} for x in python_hits[:3]],'queue':state,'topology_exit':p.returncode,'topology_saved':str(D/'inventory.json'),'read_only':True,'no_ipc_call_or_device_launch':True}
t=json.dumps(brief,separators=(',',':'))
while len(t.encode())>3800 and brief['headers']:
 brief['headers'].pop();t=json.dumps(brief,separators=(',',':'))
assert len(t.encode())<3900;print(t)
