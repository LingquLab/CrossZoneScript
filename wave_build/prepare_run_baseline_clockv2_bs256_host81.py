"""One BS256 baseline control on .81, preserving frozen Combine implementation."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
HOST='90.90.93.81'
P3='/root/deepep-build-validation/ep16-wave-p3-clockv2-build-b9eaad1-host81-v1'
BUILD='/root/deepep-build-validation/ep16-baseline-clockv2-build-048f743-host81-v1'
ROOT='/root/deepep-build-validation/ep16-baseline-clockv2-048f743-host81-bs256-v1'
overlay=json.loads((HERE/'baseline-clockv2-source-overlay.json').read_text())
PREFLIGHT=r'''
import json
from pathlib import Path
old=Path(BUILD['old']);p=json.loads((old/'prepare-receipt.json').read_text());assert p['status']=='PREPARED'
ab=Path('/root/deepep-build-validation/ep16-wave-p2p3-clockv2-ab-host81-bs256-v2/ab-receipt.json')
s=json.loads(ab.read_text());assert s['status']=='PASS' and all(c.get('active') is None for c in s['cases'].values())
assert not Path(BUILD['root']).exists() and not Path(ROOT).exists(),'Preserve prior baseline evidence'
'''
code='BUILD='+repr(dict(host=HOST,root=BUILD,old=P3))+'\nROOT='+repr(ROOT)+'\nOVERLAY='+repr(overlay)+'\n'+PREFLIGHT+'\n'+(HERE/'prepare_baseline_clockv2_remote.py').read_text()
q=subprocess.run([*find_ssh(HOST),'python3 -'],input=code,capture_output=True,text=True,timeout=2400)
Path('baseline-clockv2-build.stdout.log').write_text(q.stdout);Path('baseline-clockv2-build.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Baseline clock-v2 build stopped; inspect receipt without replay'
d=json.loads(q.stdout);assert d['status']=='PREPARED' and d['revision']==overlay['revision']
PREPARE=r'''
import hashlib,json,shutil
from pathlib import Path
build=Path(BUILD);root=Path(ROOT);p=json.loads((build/'prepare-receipt.json').read_text())
assert p['status']=='PREPARED' and p['revision']==REV
p3=json.loads((Path(P3)/'prepare-receipt.json').read_text());cfg=json.loads((build/'config.json').read_text());cfg3=json.loads((Path(P3)/'config.json').read_text())
assert cfg['cann']==cfg3['cann'] and p['sdk']==p3['sdk']
assert p['runtimes']['baseline']['sdk_lib_sha256']==p3['runtimes']['wave']['sdk_lib_sha256']
assert not root.exists();root.mkdir();cfg.update(root=str(root),bs=256);(root/'config.json').write_text(json.dumps(cfg,indent=2))
# Use the exact harness used by the P2/P3 A/B, with identical diagnostic additions.
# The baseline wheel and its Combine kernels remain from frozen a58af67 + clock-v2 only.
p.update(root=str(root),bs=256,device_launch=False,runtime_reused_from=str(build),harness=p3['harness'],harness_revision=p3['revision'],clock_protocol=2)
(root/'prepare-receipt.json').write_text(json.dumps(p,indent=2))
exec(DIAGNOSTICS)
'''
CASES=[dict(name='baseline',mode='baseline',fm='urma',wave_tokens=32,clos_owners=6)]
code='BUILD='+repr(BUILD)+'\nP3='+repr(P3)+'\nROOT='+repr(ROOT)+'\nREV='+repr(overlay['revision'])+'\nCASES='+repr(CASES)+'\n'
for key,file in [('CHECKER','check_npu_status.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+=PREPARE+'\n'+(HERE/'compact_wave_receipt.py').read_text()+'\n'+(HERE/'remote_run_baseline_clockv2_bs256.py').read_text()
q=subprocess.run([*find_ssh(HOST),'python3 -'],input=code,capture_output=True,text=True,timeout=1400)
Path('baseline-clockv2-test.stdout.log').write_text(q.stdout);Path('baseline-clockv2-test.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:d=json.loads(q.stdout);detail={k:d.get(k) for k in ['status','phase','active','failures']}
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_BASELINE_RECEIPT')
 raise AssertionError('Baseline stopped; preserve evidence without replay: '+json.dumps(detail,separators=(',',':'))[:1800])
d=json.loads(q.stdout);assert d['status']=='PASS' and d['completed']==1 and d['bs']==256
d.update(clock_protocol=2,combine_source_revision=overlay['baseline_revision'],harness_revision='b9eaad13e11e2f47f369e5e5ff8e216842ddd126',control_purpose='host81 all-MEM baseline vs prior Wave/URMA A/B')
print(json.dumps(d,separators=(',',':')))
