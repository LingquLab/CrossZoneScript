"""Reuse qualified ABI3 build for five new BS256 wave/owner configurations."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
BUILD='/root/deepep-build-validation/ep16-wave-p2-build-e95287b-host79-v1'
ROOT='/root/deepep-build-validation/ep16-wave-p2-tuned-e95287b-host79-bs256-v1'
CASES=[dict(name=mode+'-'+fm+'-w'+str(wave)+'-o'+str(owners),mode=mode,fm=fm,wave_tokens=wave,clos_owners=owners)
       for mode,fm,wave,owners in [('direct','urma',128,8),('direct','urma',256,8),('4x4','urma',32,6),('pairfold','urma',32,8),('reduce8','mem',64,6)]]
PREPARE=r'''
import json
from pathlib import Path
build=Path(BUILD);root=Path(ROOT)
s=json.loads((build/'prepare-receipt.json').read_text())
assert s['status']=='PREPARED' and s['plan_abi']==3 and s['revision']=='e95287b57ee61e4840435f460d9d5e36500c4409'
prior=Path('/root/deepep-build-validation/ep16-wave-p2-first4-e95287b-host79-bs256-v1')
p=json.loads((prior/'benchmark-receipt.json').read_text())
assert p['status']=='PASS' and p.get('active') is None and len(p['results'])==4
assert all(x['status']=='EXACT_PASS' for x in p['correctness'].values())
if not root.exists():
 root.mkdir();cfg=json.loads((build/'config.json').read_text());cfg.update(root=str(root),bs=256)
 assert cfg['host']=='90.90.93.79'
 (root/'config.json').write_text(json.dumps(cfg,indent=2))
 s.update(root=str(root),bs=256,device_launch=False,runtime_reused_from=str(build))
 (root/'prepare-receipt.json').write_text(json.dumps(s,indent=2))
'''
code='ROOT='+repr(ROOT)+'\nBUILD='+repr(BUILD)+'\nCASES='+repr(CASES)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'
code+=PREPARE+'\n'+(HERE/'compact_wave_receipt.py').read_text()+'\n'+(HERE/'remote_run_wave_p2_first4.py').read_text()
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=code,capture_output=True,text=True,timeout=5700)
Path('p2-tuned.stdout.log').write_text(q.stdout);Path('p2-tuned.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ('status','phase','completed','active')}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_STATE')
 raise AssertionError('P2 tuned BS256 stopped; inspect saved evidence without replay: '+json.dumps(detail))
d=json.loads(q.stdout)
assert d['status']=='PASS' and d['completed']==5 and d['bs']==256 and d['baseline_reexecuted'] is False
print(q.stdout.strip())
