"""Resume a verified never-launched BS512 profile after idle admission."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
PREP=r'''
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-stageprofile-772ff7d-host81-bs512-v1')
prior=json.loads((root/'prepare-receipt.json').read_text());assert prior['status']=='PREPARED'
bench=json.loads((root/'benchmark-receipt.json').read_text())
assert bench['status']=='WAITING_FOR_IDLE' and not bench.get('device_launch') and not bench.get('active')
assert not bench.get('runs') and not bench.get('results'),'Preserve launched tests; do not replay'
'''
root='/root/deepep-build-validation/ep16-wave-stageprofile-772ff7d-host81-bs512-v1'
code=PREP+'\nVERSIONS=["direct","4x4","reduce8","pairfold"]\nROOT='+repr(root)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'remote_run_five_bench.py').read_text()
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=5200)
Path('stageprofile-bs512-host81.stdout.log').write_text(q.stdout);Path('stageprofile-bs512-host81.stderr.log').write_text(q.stderr)
assert q.returncode==0,'BS512 phase profiling incomplete; inspect saved receipt and active state without replay'
d=json.loads(q.stdout)
for value in d.get('correctness',{}).values():
 errors=[v for v in value.pop('model_errors',[]) if v]
 if errors:value['model_error_max_abs']=max(v['max_abs'] for v in errors)
print(json.dumps(d,separators=(',',':')))
