import pathlib,json,subprocess,time
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-v1')
def read(p):
 for i in range(3):
  try:return json.loads(p.read_text())
  except json.JSONDecodeError:
   if i==2:raise
   time.sleep(.1)
s=read(R/'build-result.json') if (R/'build-result.json').exists() else {'status':'NO_BUILD_RECEIPT','device_launch':False};o={k:s.get(k) for k in ['revision','root','status','phase','device_launch','error','first_errors','wheel','wheel_sha256','installed_package','run_dirty','fresh_run_JIT_cache_empty']}
log=R/(str(s.get('phase',''))+'.log');o['current_log_bytes']=log.stat().st_size if log.exists() else None
if log.exists():
 lines=log.read_text(errors='replace').splitlines();o['log_stage_tail']=[x[:250] for x in lines[-5:]]
quant=[]
for name in ['mxfp8-bidir-5401975a34ed-v1','mxfp8-bidir-bb50f8db4af3-static-v1']:
 q=read(pathlib.Path('/root/tilexr-build-validation')/name/'result.json');quant.append({'sha':q['sha'],'status':q['status'],'experiment_launched':q['experiment_launched'],'run_exits':[x.get('exit') for x in q.get('runs',[])]})
o['quant_receipts']=quant
assert not s.get('device_launch',False),'Dispatch device state changed; inspect without parallel probes'
checker='/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1/check_npu_status.py';p=subprocess.run(['/usr/bin/python3',checker,str(R/'env_list.json')],capture_output=True,text=True,timeout=120);occ=json.loads(p.stdout);n=subprocess.run(['npu-smi','info','-l'],capture_output=True,text=True,timeout=30)
D=R/'dispatch-priority-status';D.mkdir(exist_ok=True);stamp=str(time.time_ns());(D/(stamp+'-occupancy.json')).write_text(p.stdout);(D/(stamp+'-npu-list.txt')).write_text(n.stdout+n.stderr)
o.update(all16_occupancy_exit=p.returncode,safe_to_use_all16=occ.get('safe_to_use',False),npu_list=n.stdout[:800],read_only=True,no_new_build_or_kernel=True)
print(json.dumps(o,separators=(',',':')))
