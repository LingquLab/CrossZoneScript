import pathlib,json,datetime
base=pathlib.Path('/root/deepep-build-validation');rows=[]
for stage,pin in [('Hidden','ba7c699d03ccc512eacf12837790f9043fb3dd2d'),('Scales','92a2ad824c3b2b6e08cd44f595cf5f13b1ab31db')]:
 root=base/('ep16-2x8p-'+pin[:12]+'-host79-v1');b=json.loads((root/'build-result.json').read_text());p=root/'dispatch-state.json';s=json.loads(p.read_text()) if p.exists() else {};runs=s.get('runs',[]);r=runs[-1] if runs else {};logs=[]
 for f in [root/'BS32/process.stdout',root/'BS32/process.stderr',root/'native-wheel.log']:
  if f.exists():logs.append({'path':str(f),'mtime_UTC':datetime.datetime.fromtimestamp(f.stat().st_mtime,datetime.timezone.utc).isoformat(),'bytes':f.stat().st_size})
 rows.append({'stage':stage,'revision':pin,'root':str(root),'build':b.get('status'),'test':s.get('status','NOT_STARTED'),'run':{k:v for k,v in r.items() if k in ['status','correctness','exit','post_idle','statistics','clock_acceptance','started_UTC','wall_seconds','error','first_errors','concurrent_build_policy']},'logs':logs})
owned=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  args=(p/'cmdline').read_bytes().replace(b'\x00',b' ').decode(errors='replace')
  if any(('ep16-2x8p-'+pin[:12]+'-host79-v1') in args for _,pin in [('Hidden','ba7c699d03ccc512eacf12837790f9043fb3dd2d'),('Scales','92a2ad824c3b2b6e08cd44f595cf5f13b1ab31db')]) and 'test_ep_low_latency.py' in args:owned.append({'pid':int(p.name),'entry':'test_ep_low_latency.py'})
 except (OSError,PermissionError):pass
print(json.dumps({'host':'90.90.93.79','sample_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'rows':rows,'matching_test_processes':owned,'read_only':True,'no_launch_or_restart':True},separators=(',',':')))
