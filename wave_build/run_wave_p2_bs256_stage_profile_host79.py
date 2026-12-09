"""Serialize after prior tests, then collect three P2 BS256 stage profiles without baseline."""
import json,runpy,sqlite3,subprocess,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
SESSION='b563aca5-0ce4-4be7-b332-a335815c49c0'
session=next(p for p in HERE.parents if p.name==SESSION)
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
# A running tuner may be between cases while devices look idle. Wait for the
# task itself to finish, rather than relying on a momentary occupancy snapshot.
end=time.monotonic()+3600
while True:
 with sqlite3.connect((session/'bridge.sqlite3').as_uri()+'?mode=ro',uri=True,timeout=10) as db:
  row=db.execute('SELECT state FROM tasks WHERE task_id=? AND iteration=1',('ep16-wave-p2-bs256-tuned-host79',)).fetchone()
 if row is None or row[0] in ('PASS','FAIL','REJECTED','CANCELLED','EXPIRED','NEEDS_HUMAN'):break
 assert time.monotonic()<end,'Parameter test still active; do not overlap profiling'
 time.sleep(30)
BUILD='/root/deepep-build-validation/ep16-wave-p2-build-e95287b-host79-v1'
ROOT='/root/deepep-build-validation/ep16-wave-p2-stageprofile-e95287b-host79-bs256-v1'
REV='e95287b57ee61e4840435f460d9d5e36500c4409'
CASES=[dict(name=mode+'-'+fm+'-w32-o'+str(owners),mode=mode,fm=fm,wave_tokens=32,clos_owners=owners)
       for mode,fm,owners in [('direct','urma',6),('4x4','urma',3),('reduce8','mem',6)]]
manifest=json.loads((HERE/'p2-profile-manifest.json').read_text())
GATE=r'''
import json
from pathlib import Path
p=Path('/root/deepep-build-validation/ep16-wave-p2-tuned-e95287b-host79-bs256-v1/benchmark-receipt.json')
if p.is_file():
 other=json.loads(p.read_text());assert other.get('active') is None,'Other case may still be running'
 assert other['status'] in ('PASS','SUBSET_PASS','WAITING_FOR_IDLE'),'Inspect failed parameter test before another device launch'
p=Path(ROOT)/'prepare-receipt.json'
if not p.is_file():
 assert not Path(ROOT).exists(),'Preserve incomplete profile preparation'
 exec(compile(PREPARE,'prepare-p2-profile','exec'))
else:
 prepared=json.loads(p.read_text())
 assert prepared['status']=='PREPARED' and prepared['profile_schema']==2 and prepared['revision']==REV
'''
code='ROOT='+repr(ROOT)+'\nBUILD='+repr(BUILD)+'\nREV='+repr(REV)+'\nCASES='+repr(CASES)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'
code+='EXPECTED_HEADER='+repr(manifest['production_header_sha256'])+'\nINSTRUMENT='+repr((HERE/'instrument_wave_p2_profile.py').read_text())+'\nREADER='+repr((HERE/'wave_p2_profile_reader.py').read_text())+'\nPREPARE='+repr((HERE/'prepare_wave_p2_profile_remote.py').read_text())+'\n'
TAIL=r"""
import contextlib,io,json
output=io.StringIO()
with contextlib.redirect_stdout(output):
 try:exec(compile(RUNNER,'p2-stage-profile-runner','exec'))
 except SystemExit as exc:exit_code=exc.code
if exit_code:
 print(output.getvalue().strip());raise SystemExit(exit_code)
exec(compile(COLLECT,'p2-profile-summary','exec'))
"""
code+='RUNNER='+repr((HERE/'remote_run_wave_p2_first4.py').read_text())+'\nANALYZER='+repr((HERE/'summarize_wave_p2_profile.py').read_text())+'\nCOLLECT='+repr((HERE/'collect_wave_p2_profile_summary_remote.py').read_text())+'\n'
code+=GATE+'\n'+(HERE/'compact_wave_receipt.py').read_text()+'\n'+TAIL
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=code,capture_output=True,text=True,timeout=4200)
Path('p2-stage-profile.stdout.log').write_text(q.stdout);Path('p2-stage-profile.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ('status','phase','completed','active')}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_PROFILE_PREPARATION_OR_LOGS')
 raise AssertionError('P2 stage profiling incomplete; inspect saved state without replay: '+json.dumps(detail))
d=json.loads(q.stdout);assert d['status']=='PASS' and len(d['profiles'])==3 and d['bs']==256
print(q.stdout.strip())
