"""Build matching P3 ABI4 runtime, then validate four BS256 candidates after idle admission."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
overlay=json.loads((HERE/'p3-clockv2-source-overlay.json').read_text())
REV=overlay['revision']
CHECKER=(HERE/'check_npu_status.py').read_text()
probe_code="import json,subprocess\ninventory={'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'90.90.93.188','ssh':'local'}]}\nq=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)\nassert q.returncode in (0,1,3)\nd=json.loads(q.stdout)['environments'][0]\nprint(json.dumps(dict(host='90.90.93.188',status=d['status'],busy_or_unknown=[x['id'] for x in d['devices'] if x['state']!='idle'],device_launch=False)))"
probe=subprocess.run([*find_ssh('90.90.93.188'),'python3 -'],input='CHECKER='+repr(CHECKER)+'\n'+probe_code,capture_output=True,text=True,timeout=90)
Path('host188-occupancy.stdout.log').write_text(probe.stdout);Path('host188-occupancy.stderr.log').write_text(probe.stderr)
capacity188=json.loads(probe.stdout) if probe.returncode==0 else dict(host='90.90.93.188',status='probe_failed',device_launch=False)
BUILD='/root/deepep-build-validation/ep16-wave-p3-clockv2-build-b9eaad1-host81-v1'
ROOT='/root/deepep-build-validation/ep16-wave-p3-clockv2-first4-b9eaad1-host81-bs256-v1'
CASES=[dict(name=mode+'-'+fm+'-w'+str(wave)+'-o'+str(owners),mode=mode,fm=fm,wave_tokens=wave,clos_owners=owners)
       for mode,fm,wave,owners in [('reduce8','mem',32,6),('4x4','urma',32,6),('direct','urma',128,8),('direct','urma',256,8)]]
PREFLIGHT=r'''
import json
from pathlib import Path
# Read prior local work; an existing running/incomplete case must not be replayed.
for path in ['/root/deepep-build-validation/ep16-wave-p2-tuned-e95287b-host81-bs256-v1','/root/deepep-build-validation/ep16-wave-p2-stageprofile-e95287b-host81-bs256-v1']:
 p=Path(path)/'benchmark-receipt.json'
 if p.is_file():
  previous=json.loads(p.read_text());assert previous.get('active') is None,'Prior case may still be running'
assert not Path(BUILD['root']).exists(),'P3 build exists; inspect saved receipt without rebuilding'
assert not Path(ROOT).exists(),'P3 test root exists; inspect saved state without replay'
'''
build=dict(host='90.90.93.81',root=BUILD,old='/root/deepep-build-validation/ep16-wave-p3-build-f70dcf5-host81-v1')
code='BUILD='+repr(build)+'\nROOT='+repr(ROOT)+'\nOVERLAY='+repr(overlay)+'\n'+PREFLIGHT+'\n'+(HERE/'prepare_wave_p3_clockv2_remote.py').read_text()
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
Path('p3-build.stdout.log').write_text(q.stdout);Path('p3-build.stderr.log').write_text(q.stderr)
if q.returncode:
 try:
  d=json.loads(q.stdout);last=(d.get('checks') or [{}])[-1]
  detail=dict(status=d.get('status'),phase=d.get('phase'),first_errors=[s[:260] for s in last.get('first_errors',[])[:2]])
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_BUILD_LOGS')
 raise AssertionError('P3 build stopped; no P3 device tests launched: '+json.dumps(detail))
d=json.loads(q.stdout)
assert d['status']=='PREPARED' and d['plan_abi']==4 and d['revision']==REV
PREPARE=r'''
import json
from pathlib import Path
build=Path(BUILD);root=Path(ROOT)
p=json.loads((build/'prepare-receipt.json').read_text())
assert p['status']=='PREPARED' and p['plan_abi']==4 and p['revision']==REV
assert not root.exists(),'Preserve existing P3 test state'
root.mkdir();cfg=json.loads((build/'config.json').read_text());cfg.update(root=str(root),bs=256)
assert cfg['host']=='90.90.93.81'
(root/'config.json').write_text(json.dumps(cfg,indent=2))
p.update(root=str(root),bs=256,device_launch=False,runtime_reused_from=str(build))
(root/'prepare-receipt.json').write_text(json.dumps(p,indent=2))
exec(DIAGNOSTICS)
'''
code='DIAGNOSTICS='+repr((HERE/'prepare_clockv2_evidence_remote.py').read_text())+'\nBUILD='+repr(BUILD)+'\nROOT='+repr(ROOT)+'\nREV='+repr(REV)+'\nCASES='+repr(CASES)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'
code+=PREPARE+'\n'+(HERE/'compact_wave_receipt.py').read_text()+'\n'+(HERE/'remote_run_wave_p3_clockv2_bs256.py').read_text()
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=4500)
Path('p3-first4.stdout.log').write_text(q.stdout);Path('p3-first4.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ('status','phase','completed','active')}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_TEST_LOGS')
 raise AssertionError('P3 BS256 incomplete; inspect saved receipt without replay: '+json.dumps(detail))
d=json.loads(q.stdout);assert d['status']=='PASS' and d['completed']==4 and d['bs']==256
assert d['baseline_reexecuted'] is False
d['occupancy188']=capacity188;d['clock_protocol']=2;d['clock_settings']='original defaults, unchanged gates';text=json.dumps(d,separators=(',',':'));assert len(text.encode())<=4096;print(text)
