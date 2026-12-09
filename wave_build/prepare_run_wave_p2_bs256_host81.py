"""Prepare P2 independently on .81 and test BS256; preserve .79's existing worker."""
import contextlib,io,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
HOST='90.90.93.81'
BUILD='/root/deepep-build-validation/ep16-wave-p2-build-e95287b-host81-v1'
ROOT='/root/deepep-build-validation/ep16-wave-p2-first4-e95287b-host81-bs256-v1'
CASES=[dict(name=mode+'-'+fm+'-w32-o'+str(owners),mode=mode,fm=fm,wave_tokens=32,clos_owners=owners)
       for mode,fm,owners in [('direct','urma',6),('4x4','urma',3),('reduce8','mem',6),('pairfold','urma',6)]]
PROBE79=r'''
import json
from pathlib import Path
p=Path('/root/deepep-build-validation/ep16-wave-p2-first4-e95287b-host79-bs256-v1/benchmark-receipt.json')
s=json.loads(p.read_text()) if p.is_file() else {}
print(json.dumps(dict(status=s.get('status','MISSING'),phase=s.get('phase'),completed=len(s.get('results',{})),active=s.get('active') is not None),separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=PROBE79,capture_output=True,text=True,timeout=90)
Path('p2-host79-observed.stdout.log').write_text(q.stdout);Path('p2-host79-observed.stderr.log').write_text(q.stderr)
observed79=json.loads(q.stdout) if q.returncode==0 else dict(status='UNKNOWN')
probe='BUILD='+repr(BUILD)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+r'''
import json,subprocess
from pathlib import Path
root=Path(BUILD);p=root/'prepare-receipt.json'
s=json.loads(p.read_text()) if p.is_file() else {}
inventory={'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'90.90.93.81','ssh':'local'}]}
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3)
v=json.loads(q.stdout)['environments'][0]
print(json.dumps(dict(root_exists=root.exists(),build_status=s.get('status'),occupancy=v['status'],busy_or_unknown=[x['id'] for x in v['devices'] if x['state']!='idle']),separators=(',',':')))
'''
q=subprocess.run([*find_ssh(HOST),'python3 -'],input=probe,capture_output=True,text=True,timeout=120)
Path('p2-host81-probe.stdout.log').write_text(q.stdout);Path('p2-host81-probe.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Host81 status indeterminate; no build or test started'
initial=json.loads(q.stdout)
if initial['root_exists']:
 assert initial['build_status']=='PREPARED','Preserve existing partial host81 build; inspect its saved receipt'
else:
 overlay=json.loads((HERE/'p2-source-overlay.json').read_text())
 build=dict(host=HOST,root=BUILD,old='/root/deepep-build-validation/ep16-wave-clockfix-772ff7d-host81-bs128-v1')
 code='BUILD='+repr(build)+'\nOVERLAY='+repr(overlay)+'\n'+(HERE/'prepare_wave_p2_remote.py').read_text()
 q=subprocess.run([*find_ssh(HOST),'python3 -'],input=code,capture_output=True,text=True,timeout=2100)
 Path('p2-host81-build.stdout.log').write_text(q.stdout);Path('p2-host81-build.stderr.log').write_text(q.stderr)
 if q.returncode:
  try:
   d=json.loads(q.stdout);last=(d.get('checks') or [{}])[-1]
   detail=dict(status=d.get('status'),phase=d.get('phase'),first_errors=[s[:260] for s in last.get('first_errors',[])[:2]])
  except (ValueError,TypeError):detail=dict(status='READ_SAVED_BUILD_LOGS')
  raise AssertionError('P2 host81 build stopped; no device test launched: '+json.dumps(detail))
 assert json.loads(q.stdout)['status']=='PREPARED'
PREPARE=r'''
import json
from pathlib import Path
build=Path(BUILD);root=Path(ROOT)
s=json.loads((build/'prepare-receipt.json').read_text())
assert s['status']=='PREPARED' and s['plan_abi']==3 and s['revision']=='e95287b57ee61e4840435f460d9d5e36500c4409'
if not root.exists():
 root.mkdir();cfg=json.loads((build/'config.json').read_text())
 cfg.update(root=str(root),bs=256);assert cfg['host']=='90.90.93.81'
 (root/'config.json').write_text(json.dumps(cfg,indent=2))
 s.update(root=str(root),bs=256,device_launch=False,runtime_reused_from=str(build))
 (root/'prepare-receipt.json').write_text(json.dumps(s,indent=2))
'''
code='ROOT='+repr(ROOT)+'\nBUILD='+repr(BUILD)+'\nCASES='+repr(CASES)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'
code+=PREPARE+'\n'+(HERE/'compact_wave_receipt.py').read_text()+'\n'+(HERE/'remote_run_wave_p2_first4.py').read_text()
q=subprocess.run([*find_ssh(HOST),'python3 -'],input=code,capture_output=True,text=True,timeout=4500)
Path('p2-host81-first4.stdout.log').write_text(q.stdout);Path('p2-host81-first4.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ('status','phase','completed','active')}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_TEST_LOGS')
 raise AssertionError('P2 host81 candidates stopped; preserve saved state: '+json.dumps(detail))
d=json.loads(q.stdout)
d['initial_host81_occupancy']=initial
d['host79_observed_before_host81_build']=observed79
d['baseline_comparison']='Historical host79 BS256; cross-host comparison, baseline not rerun'
text=json.dumps(d,separators=(',',':'));assert len(text.encode())<=4096
print(text)
