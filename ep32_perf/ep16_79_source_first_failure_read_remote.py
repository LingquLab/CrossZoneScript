"""Read only the stopped counts receipt and bounded error evidence; never launch/restart."""
import datetime,json,pathlib,re
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-de508ad2e7e9-host79-v1');D=R/'BS32-counts'
state=json.loads((R/'diagnostic-counts-state.json').read_text())
brief={k:state[k] for k in ['revision','status','phase','mode','exit','post_idle','error','first_errors','started_UTC','captures','core_records'] if k in state}
output=pathlib.Path(state['output']) if state.get('output') else None
files=sorted(output.glob('case_00000/normal/ll_reference_profile/dispatch/rank_*/sample_*.json')) if output else []
brief.update(sample_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat(),saved_capture_files=len(files),initial_input_audit_files=len(list((D/'input-audit'/'initial').glob('rank_*/native-inputs.json'))),profile_input_audit_files=len(list((D/'input-audit').glob('profile_*/rank_*/native-inputs.json'))),read_only=True,no_launch_restart_or_signal=True)
logs=[]
for name in ['process.stderr','process.stdout']:
 p=D/name
 if not p.exists():continue
 lines=p.read_text(errors='replace').splitlines();matches=[]
 for i,line in enumerate(lines):
  if re.search(r'Error:|error:|Traceback|AssertionError|ProcessRaisedException|RuntimeError|SyntaxError|AttributeError|ModuleNotFoundError|ImportError|usage:|unrecognized arguments',line):
   matches.append((i,line[:450]))
 logs.append(dict(path=str(p),bytes=p.stat().st_size,mtime_UTC=datetime.datetime.fromtimestamp(p.stat().st_mtime,datetime.timezone.utc).isoformat(),first_matches=matches[:12],tail=lines[-14:]))
brief['logs']=logs
text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<12000;print(text)
