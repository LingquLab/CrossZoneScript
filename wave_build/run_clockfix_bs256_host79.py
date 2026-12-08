"""Run the prepared four-mode BS256 matrix, with standard idle admission."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
root='/root/deepep-build-validation/ep16-wave-clockfix-772ff7d-host79-bs256-v1'
code='VERSIONS=["direct","4x4","reduce8","pairfold"]\nROOT='+repr(root)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'remote_run_five_bench.py').read_text()
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=code,capture_output=True,text=True,timeout=4200)
Path('clockfix-bs256-host79.stdout.log').write_text(q.stdout);Path('clockfix-bs256-host79.stderr.log').write_text(q.stderr)
assert q.returncode==0,'BS256 Wave matrix incomplete; inspect saved receipt and active state without replay'
d=json.loads(q.stdout)
for value in d.get('correctness',{}).values():
 errors=[v for v in value.pop('model_errors',[]) if v]
 if errors:value['model_error_max_abs']=max(v['max_abs'] for v in errors)
print(json.dumps(d,separators=(',',':')))
