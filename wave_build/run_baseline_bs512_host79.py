"""Use the available host79 for the never-launched BS512 baseline case."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
PREP=r'''
import json
from pathlib import Path
old=Path('/root/deepep-build-validation/ep16-five-bench-f2d2240-host79-bs256-v1')
root=Path('/root/deepep-build-validation/ep16-five-bench-f2d2240-host79-bs512-v1')
assert not root.exists(), 'BS512 host79 attempt exists; inspect saved evidence without replay'
prior=json.loads((old/'prepare-receipt.json').read_text());assert prior['status']=='PREPARED'
bench=json.loads((old/'benchmark-receipt.json').read_text())
assert bench['status']=='SUBSET_PASS' and not bench.get('active')
assert bench['correctness']['baseline']['status']=='EXACT_PASS'
root.mkdir()
cfg=json.loads((old/'config.json').read_text());cfg.update(bs=512,root=str(root))
(root/'config.json').write_text(json.dumps(cfg,indent=2))
prior.update(bs=512,root=str(root),runtime_reused_from=str(old),device_launch=False)
(root/'prepare-receipt.json').write_text(json.dumps(prior,indent=2))
'''
code=PREP+'\nVERSIONS=["baseline"]\nROOT='+repr('/root/deepep-build-validation/ep16-five-bench-f2d2240-host79-bs512-v1')+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+(HERE/'remote_run_five_bench.py').read_text()
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=code,capture_output=True,text=True,timeout=1200)
Path('baseline-bs512-host79.stdout.log').write_text(q.stdout);Path('baseline-bs512-host79.stderr.log').write_text(q.stderr)
assert q.returncode==0,'BS512 baseline incomplete; inspect saved host79 BS512 receipt and active processes without replay'
d=json.loads(q.stdout)
for value in d.get('correctness',{}).values():value.pop('model_errors',None)
print(json.dumps(d,separators=(',',':')))
