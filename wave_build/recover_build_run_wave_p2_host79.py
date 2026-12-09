"""Check missing-build effects, build only if absent, then test four BS256 candidates."""
import contextlib,io,json,runpy,sqlite3,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
SESSION='b563aca5-0ce4-4be7-b332-a335815c49c0'
session=next(p for p in HERE.parents if p.name==SESSION)
dbpath=session/'bridge.sqlite3'
assert dbpath.is_file(),'Cannot establish earlier build request state'
with sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True,timeout=10) as db:
 rows=list(db.execute('SELECT iteration,state FROM tasks WHERE task_id=? ORDER BY iteration',('ep16-wave-p2-abi3-cann-native-build-host79',)))
assert all(state in ('PASS','FAIL','REJECTED','CANCELLED','EXPIRED','NEEDS_HUMAN') for _,state in rows),'Original build may still be active; inspect without replay'
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
PROBE=r'''
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-p2-build-e95287b-host79-v1')
receipt=root/'prepare-receipt.json'
active=[]
for proc in Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  cwd=str((proc/'cwd').resolve());cmd=(proc/'cmdline').read_bytes()
 except (OSError,RuntimeError):continue
 if cwd==str(root) or cwd.startswith(str(root)+'/') or str(root).encode() in cmd:
  active.append(int(proc.name))
state=json.loads(receipt.read_text()) if receipt.is_file() else {}
print(json.dumps(dict(root_exists=root.exists(),receipt_exists=receipt.is_file(),build_status=state.get('status'),active_pids=active),separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=PROBE,capture_output=True,text=True,timeout=120)
Path('p2-build-recovery-probe.stdout.log').write_text(q.stdout)
Path('p2-build-recovery-probe.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Build recovery probe failed; no build or test started'
probe=json.loads(q.stdout)
assert not probe['active_pids'],'An existing build is active; do not replay'
if probe['root_exists']:
 assert probe['receipt_exists'] and probe['build_status']=='PREPARED','Preserve partial or failed build; inspect saved logs'
else:
 assert not probe['receipt_exists']
 output=io.StringIO()
 try:
  with contextlib.redirect_stdout(output):runpy.run_path(str(HERE/'prepare_wave_p2_host79.py'),run_name='__main__')
 except Exception:
  saved=Path('p2-build.stdout.log')
  try:
   build=json.loads(saved.read_text());last=(build.get('checks') or [{}])[-1]
   detail=dict(status=build.get('status'),phase=build.get('phase'),first_errors=[s[:260] for s in last.get('first_errors',[])[:2]])
  except (OSError,ValueError,TypeError):detail=dict(status='READ_SAVED_BUILD_LOGS')
  raise AssertionError('P2 build stopped; no device test launched: '+json.dumps(detail)) from None
 Path('p2-build-recovery-summary.json').write_text(output.getvalue())
output=io.StringIO()
with contextlib.redirect_stdout(output):runpy.run_path(str(HERE/'run_wave_p2_first4_host79.py'),run_name='__main__')
report=json.loads(output.getvalue())
report['build_recovery']=dict(previous_requests=rows,built_now=not probe['root_exists'],previous_active_pids=probe['active_pids'])
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
print(text)
