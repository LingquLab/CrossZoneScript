"""Inspect P2 build, then run fresh BS256 candidates if built and idle. No baseline replay."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
BUILD='/root/deepep-build-validation/ep16-wave-p2-build-e95287b-host79-v1'
ROOT='/root/deepep-build-validation/ep16-wave-p2-first4-e95287b-host79-bs256-v1'
CASES=[dict(name=mode+'-'+fm+'-w32-o'+str(owners),mode=mode,fm=fm,wave_tokens=32,clos_owners=owners)
       for mode,fm,owners in [('direct','urma',6),('4x4','urma',3),('reduce8','mem',6),('pairfold','urma',6)]]
PREPARE=r'''
import json,time
from pathlib import Path
build=Path(BUILD);root=Path(ROOT);receipt=build/'prepare-receipt.json'
deadline=time.monotonic()+180
while True:
 state=json.loads(receipt.read_text()) if receipt.is_file() else {}
 if state.get('status')!='BUILDING' or time.monotonic()>=deadline:break
 time.sleep(5)
if state.get('status')!='PREPARED':
 report=dict(status='BUILD_NOT_PREPARED',device_launch=False,build_status=state.get('status','MISSING'),phase=state.get('phase'),checks=state.get('checks',[]))
 text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
 print(text);raise SystemExit(1)
assert state['plan_abi']==3 and state['revision']=='e95287b57ee61e4840435f460d9d5e36500c4409'
assert state['runtimes']['wave']['revision']==state['revision']
if not root.exists():
 root.mkdir()
 cfg=json.loads((build/'config.json').read_text());cfg.update(root=str(root),bs=256)
 (root/'config.json').write_text(json.dumps(cfg,indent=2))
 state.update(root=str(root),bs=256,device_launch=False,runtime_reused_from=str(build))
 (root/'prepare-receipt.json').write_text(json.dumps(state,indent=2))
'''
code='BUILD='+repr(BUILD)+'\nROOT='+repr(ROOT)+'\nCASES='+repr(CASES)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'
code+=PREPARE+'\n'+(HERE/'compact_wave_receipt.py').read_text()+'\n'+(HERE/'remote_run_wave_p2_first4.py').read_text()
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=code,capture_output=True,text=True,timeout=4500)
Path('p2-first4.stdout.log').write_text(q.stdout)
Path('p2-first4.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 # Never replay a build or failed device case to recover output.
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ('status','build_status','phase','completed','active')}
 except (ValueError,TypeError):detail={'status':'READ_SAVED_LOGS'}
 raise AssertionError('P2 candidates incomplete; inspect saved receipt without replay: '+json.dumps(detail))
d=json.loads(q.stdout)
assert d['status']=='PASS' and d['completed']==4 and d['bs']==256 and d['baseline_reexecuted'] is False
print(q.stdout.strip())
