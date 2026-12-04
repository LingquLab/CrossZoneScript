"""Bounded read-only status of the already submitted TileXR core-total run."""
import pathlib,json,datetime,subprocess
R=pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-b0406146962c-host79-v1');D=R/'core-total'
def read(p):return json.loads(p.read_text()) if p.exists() else None
b=read(R/'build-result.json');c=read(R/'capture-state.json');s=read(D/'state.json');logs=[]
for p in [D/'process.stdout',D/'process.stderr',R/'msprof-help.log']:
 if p.exists():
  stat=p.stat();logs.append({'path':str(p),'bytes':stat.st_size,'mtime_UTC':datetime.datetime.fromtimestamp(stat.st_mtime,datetime.timezone.utc).isoformat(),'tail':p.read_text(errors='replace')[-900:]})
workers=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  cmd=(p/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  if str(R) in cmd and any(x in cmd for x in ['msprof','run_dispatch_ep16.py','ubx_dispatch_hardware_ep16']):workers.append({'pid':int(p.name),'command':cmd[:500]})
 except (OSError,PermissionError):pass
r={'sample_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'build_status':b['status'] if b else None,'capture_status':c['status'] if c else None,'logical_sha256':c.get('logical_sha256') if c else None,'profiler':b.get('profiler') if b else None,'state':s,'logs':logs,'matching_processes':workers,'read_only':True,'no_launch_restart_or_signal':True}
# Detailed state is local; keep the transport bounded and focused.
if s:r['state']={k:s.get(k) for k in ['status','mode','warmup','measured','started_UTC','exit','wall_seconds','post_idle','error','formal_task_duration_status','ranks','same_core_records']}
t=json.dumps(r,separators=(',',':'));assert len(t.encode())<6500;print(t)
