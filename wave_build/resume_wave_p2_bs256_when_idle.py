"""Wait at most one hour for idle admission, preserving completed P2 BS256 cases."""
import ast,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
ROOT='/root/deepep-build-validation/ep16-wave-p2-first4-e95287b-host79-bs256-v1'
BUILD='/root/deepep-build-validation/ep16-wave-p2-build-e95287b-host79-v1'
CASES=[dict(name=mode+'-'+fm+'-w32-o'+str(owners),mode=mode,fm=fm,wave_tokens=32,clos_owners=owners)
       for mode,fm,owners in [('direct','urma',6),('4x4','urma',3),('reduce8','mem',6),('pairfold','urma',6)]]
REMOTE=r'''
import contextlib,io,json,time
from pathlib import Path
build=json.loads((Path(BUILD)/'prepare-receipt.json').read_text())
assert build['status']=='PREPARED' and build['plan_abi']==3 and build['revision']=='e95287b57ee61e4840435f460d9d5e36500c4409'
receipt=Path(ROOT)/'benchmark-receipt.json'
prior=json.loads(receipt.read_text())
assert prior['status']=='WAITING_FOR_IDLE' and prior.get('active') is None
assert prior.get('requested_cases')==CASES
wait_deadline=time.monotonic()+3600
attempts=0
while True:
 attempts+=1
 output=io.StringIO()
 namespace=dict(ROOT=ROOT,CASES=CASES,CHECKER=CHECKER,summarize=summarize)
 with contextlib.redirect_stdout(output):
  try:exec(compile(RUNNER,'p2-bs256-runner','exec'),namespace)
  except SystemExit as exc:exit_code=exc.code
 d=json.loads(output.getvalue())
 d['idle_attempts']=attempts;d['idle_interval_seconds']=300
 d['build_checks']=build['checks']
 d['wheel_sha256']=build['runtimes']['wave']['wheel_sha256']
 if d['status']!='WAITING_FOR_IDLE' or time.monotonic()>=wait_deadline:break
 # Busy-device waiting only. Failed tests and running processes never replay.
 time.sleep(min(300,max(0,wait_deadline-time.monotonic())))
text=json.dumps(d,separators=(',',':'));assert len(text.encode())<=4096
print(text)
raise SystemExit(0 if d['status']=='PASS' else 1)
'''
code='ROOT='+repr(ROOT)+'\nBUILD='+repr(BUILD)+'\nCASES='+repr(CASES)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\nRUNNER='+repr((HERE/'remote_run_wave_p2_first4.py').read_text())+'\n'
code+=(HERE/'compact_wave_receipt.py').read_text()+'\n'+REMOTE
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=code,capture_output=True,text=True,timeout=9000)
Path('p2-idle-resume.stdout.log').write_text(q.stdout)
Path('p2-idle-resume.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ('status','phase','completed','active')}
 except (ValueError,TypeError):detail={'status':'READ_SAVED_STATE'}
 raise AssertionError('P2 BS256 sequence stopped; inspect saved receipt, do not replay: '+json.dumps(detail))
print(q.stdout.strip())
