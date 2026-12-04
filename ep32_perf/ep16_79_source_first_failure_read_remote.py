"""Read stopped counts evidence only; bound every exported field, never launch/restart/signal."""
import datetime,json,pathlib,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-de508ad2e7e9-host79-v1');D=R/'BS32-counts'
state=json.loads((R/'diagnostic-counts-state.json').read_text())
brief={k:state[k] for k in ['revision','status','phase','mode','exit','post_idle','started_UTC','captures','core_records'] if k in state}
brief['error']=str(state.get('error',''))[:220]
output=pathlib.Path(state['output']) if state.get('output') else None
brief.update(saved_capture_files=len(list(output.glob('case_00000/normal/ll_reference_profile/dispatch/rank_*/sample_*.json'))) if output else 0,initial_input_audit_files=len(list((D/'input-audit'/'initial').glob('rank_*/native-inputs.json'))),profile_input_audit_files=len(list((D/'input-audit').glob('profile_*/rank_*/native-inputs.json'))),read_only=True,no_launch_restart_or_signal=True)
logs=[]
for name in ['process.stderr','process.stdout']:
 p=D/name
 if not p.exists():continue
 lines=p.read_text(errors='replace').splitlines()
 specific=[line[:320] for line in lines if re.search(r'RuntimeError:|AssertionError:|AttributeError:|ModuleNotFoundError:|ImportError:|SyntaxError:|error:|unrecognized arguments',line)]
 logs.append(dict(name=name,bytes=p.stat().st_size,mtime_UTC=datetime.datetime.fromtimestamp(p.stat().st_mtime,datetime.timezone.utc).isoformat(),first_errors=specific[:2],last_lines=[line[:180] for line in lines[-3:]]))
brief['logs']=logs
occupancy=[]
for p in [D/'pre-idle.json',D/'post-idle.json']:
 if p.exists():
  item=json.loads(p.read_text());occupancy.append(dict(name=p.name,mtime_UTC=datetime.datetime.fromtimestamp(p.stat().st_mtime,datetime.timezone.utc).isoformat(),safe_to_use=item.get('safe_to_use'),receipt_fields=list(item)[:12]))
brief['saved_occupancy']=occupancy
owned=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  cmd=(p/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  if str(R) in cmd and ('test_ep_low_latency.py' in cmd or 'source_first_input_audit.py' in cmd):owned.append(int(p.name))
 except OSError:pass
brief['matching_owned_process_pids']=owned[:32]
brief['sample_UTC']=datetime.datetime.now(datetime.timezone.utc).isoformat()
text=json.dumps(brief,separators=(',',':'))
if len(text.encode())>3500:
 for row in logs:row.pop('last_lines',None)
 text=json.dumps(brief,separators=(',',':'))
print(text)
