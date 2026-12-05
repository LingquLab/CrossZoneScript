"""Read stopped R1 device-run receipt and first errors only; no launch/restart/signal."""
import datetime,json,pathlib,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-8ea89220872f-host79-v1');D=R/'BS32';state=json.loads((R/'dispatch-state.json').read_text());run=state['runs'][-1] if state.get('runs') else {}
brief=dict(status=state.get('status'),revision=state.get('revision'),run={k:run[k] for k in ['status','correctness','exit','post_idle','started_UTC','wall_seconds','error','first_errors','output','wheel_sha256','clock_acceptance'] if k in run},read_only=True,no_launch_restart_or_signal=True,sample_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),root=str(R))
logs=[]
for name in ['process.stderr','process.stdout']:
 p=D/name
 if not p.exists():continue
 rows=p.read_text(errors='replace').splitlines();errors=[line[:450] for line in rows if re.search(r'RuntimeError:|AssertionError:|ValueError:|TypeError:|AttributeError:|error:|fatal error:|CMake Error|TimeoutError:',line)]
 logs.append(dict(name=name,bytes=p.stat().st_size,first_errors=errors[:5],tail=[x[:230] for x in rows[-3:]]))
brief['logs']=logs
brief['saved_occupancy']=[]
for name in ['pre-idle.json','post-idle.json']:
 p=D/name
 if p.exists():
  value=json.loads(p.read_text());brief['saved_occupancy'].append(dict(name=name,safe_to_use=value.get('safe_to_use'),mtime_UTC=datetime.datetime.fromtimestamp(p.stat().st_mtime,datetime.timezone.utc).isoformat()))
O=pathlib.Path(run['output']) if run.get('output') else None
brief['summary_exists']=bool(O and (O/'summary.json').exists())
brief['clock_files']=len(list(O.rglob('clock_alignment.json'))) if O and O.exists() else 0
brief['matching_owned_process_pids']=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  if str(R) in cmd and 'test_ep_low_latency.py' in cmd:brief['matching_owned_process_pids'].append(int(proc.name))
 except OSError:pass
text=json.dumps(brief,separators=(',',':'))
assert len(text.encode())<11000
print(text)
