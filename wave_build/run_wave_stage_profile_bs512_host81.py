"""Profile BS512 four Wave modes using the completed isolated stage runtime."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
PREP=r'''
import json
from pathlib import Path
old=Path('/root/deepep-build-validation/ep16-wave-stageprofile-772ff7d-host81-bs128-v1')
root=Path('/root/deepep-build-validation/ep16-wave-stageprofile-772ff7d-host81-bs512-v1')
assert not root.exists(),'Host81 BS512 attempt exists; inspect saved evidence without replay'
prior=json.loads((old/'prepare-receipt.json').read_text());assert prior['status']=='PREPARED'
bench=json.loads((old/'benchmark-receipt.json').read_text())
assert bench['status']=='SUBSET_PASS' and not bench.get('active')
assert all(bench['correctness'][v]['status']=='EXACT_PASS' for v in ['direct','4x4','reduce8','pairfold'])
root.mkdir();cfg=json.loads((old/'config.json').read_text());cfg.update(bs=512,root=str(root))
(root/'config.json').write_text(json.dumps(cfg,indent=2))
prior.update(root=str(root),bs=512,runtime_reused_from=str(old),device_launch=False)
(root/'prepare-receipt.json').write_text(json.dumps(prior,indent=2))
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
