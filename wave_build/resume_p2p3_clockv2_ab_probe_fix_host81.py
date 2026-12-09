"""Reuse both prepared runtimes after the CPU-only provenance import failure."""
import ast,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
P2='/root/deepep-build-validation/ep16-wave-p2-clockv2-build-af83277-host81-v1'
P3='/root/deepep-build-validation/ep16-wave-p3-clockv2-build-b9eaad1-host81-v1'
OLD='/root/deepep-build-validation/ep16-wave-p2p3-clockv2-ab-host81-bs256-v1'
ROOT='/root/deepep-build-validation/ep16-wave-p2p3-clockv2-ab-host81-bs256-v2'
PRECHECK=r'''
import json
from pathlib import Path
old=Path(OLD);state=json.loads((old/'ab-receipt.json').read_text())
assert state['status']=='FAIL' and not state.get('cases') and not state.get('provenance')
assert not state.get('phase'),'Prior attempt reached device execution; inspect instead of replaying'
for label in ['p2','p3']:assert not (old/label).exists(),'Unexpected prior variant state'
stderr=(old/'p2-provenance.stderr.log').read_text()
assert 'libtorch_npu.so: cannot open shared object file' in stderr
assert not Path(ROOT).exists(),'Recovery root exists; inspect without replay'
'''
tree=ast.parse((HERE/'prepare_run_p2p3_clockv2_ab_host81.py').read_text())
runs=[ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='RUN' for t in n.targets)]
assert len(runs)==1 and 'import hashlib,json,torch,torch_npu,deep_ep;' in runs[0]
compile(runs[0],'recovered-ab','exec')
code='P2='+repr(P2)+'\nP3='+repr(P3)+'\nOLD='+repr(OLD)+'\nROOT='+repr(ROOT)+'\nP2REV='+repr('af8327766fe15646ecb4fbf169c40ed353d04b27')+'\n'
for key,file in [('RUNNER','remote_run_wave_p2p3_clockv2_ab_case.py'),('COMPACT','compact_wave_receipt.py'),('CHECKER','check_npu_status.py'),('DIAGNOSTICS','prepare_clockv2_evidence_remote.py')]:code+=key+'='+repr((HERE/file).read_text())+'\n'
code+=PRECHECK+'\n'+runs[0]
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=2500)
Path('ab-probe-recovery.stdout.log').write_text(q.stdout);Path('ab-probe-recovery.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.returncode:
 try:
  d=json.loads(q.stdout);detail=dict(status=d.get('status'),error_type=d.get('error_type'),cases=d.get('cases',{}))
 except (ValueError,TypeError):detail=dict(status='READ_SAVED_RECOVERY_STATE')
 raise AssertionError('A/B recovery stopped; inspect state without replay: '+json.dumps(detail,separators=(',',':'))[:1800])
d=json.loads(q.stdout);assert d['status']=='PASS' and len(d['cases'])==2
print(q.stdout.strip())
