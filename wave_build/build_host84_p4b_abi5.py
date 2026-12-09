"""Build pinned P4-B ABI5 on host84; no NPU context or benchmark launch."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
overlay=json.loads((HERE/'p4b-abi5-overlay.json').read_text())
BUILD=dict(host='90.90.93.84',root='/root/deepep-build-validation/ep16-wave-p4b-b5d13fa-host84-build-v1',old='/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/p3-build-clean-v1')
source=(HERE/'prepare_gate0_p3_host188_remote.py').read_text().replace('plan_abi=4','plan_abi=5').replace('ep16_wave_plan._ABI==4','ep16_wave_plan._ABI==5').replace('ABI4_CPU_IMPORT_PASS','ABI5_CPU_IMPORT_PASS').replace('ABI-v4','ABI-v5')
# Delay CPU compilation until the in-flight baseline/P3 sequence has finished.
gate=r'''
import json,time
from pathlib import Path
receipt=Path('/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v2/measurements-p3-bs512-screen-v1/step1-receipt.json')
deadline=time.monotonic()+900
while receipt.is_file():
 current=json.loads(receipt.read_text())
 if current.get('status') in ('PASS','FAIL','ISOLATION_NOT_ESTABLISHED'):break
 if time.monotonic()>=deadline:raise AssertionError('BS512 controls still pending; no P4-B build or device test started')
 time.sleep(30)
'''
q=subprocess.run([*ssh,'python3 -'],input='BUILD='+repr(BUILD)+'\nOVERLAY='+repr(overlay)+'\n'+gate+source,capture_output=True,text=True,timeout=3400)
Path('p4b-build.stdout.log').write_text(q.stdout);Path('p4b-build.stderr.log').write_text(q.stderr)
try:d=json.loads(q.stdout)
except ValueError:raise AssertionError('P4-B build produced no receipt; inspect saved local logs without replay')
r={k:d.get(k) for k in ['status','revision','plan_abi','phase','error_type','checks']};r.update(host='90.90.93.84',device_launch=False)
s=json.dumps(r,separators=(',',':'));assert len(s.encode())<=4096
if q.returncode or d['status']!='PREPARED':raise AssertionError('P4-B build stopped: '+s)
print(s)
