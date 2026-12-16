"""Read original-pair deployment and controller checkpoints without launching work."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / 'ep16_smoke'))
from auth import run_jump

code = '''import json,time
from pathlib import Path
result=dict(read_only=True,new_benchmark_started=False,checked_at_epoch=time.time())
for label,relative in [
 ('deployment','tilexr-mte3-originalpair-deploy-4abdd6b8-v1/result.json'),
 ('controller','tilexr-native-controller-mte3-originalpair-57to58-v1/status.json'),
 ('completed','tilexr-native-controller-mte3-originalpair-57to58-v1/result.json')]:
 p=Path('/dev/shm')/relative
 if not p.exists():
  result[label]=dict(exists=False,directory_exists=p.parent.exists());continue
 r=json.loads(p.read_text())
 row={k:r[k] for k in ['phase','status','npu_started','all_prepared','revision','selected','error','performance_contended','cleanup','ranks_verified','cases','address_alignment_verified'] if k in r}
 row.update(exists=True,checkpoint_age_seconds=round(time.time()-p.stat().st_mtime,1))
 row['states']=[{k:s[k] for k in ['status','exit','reason','error'] if k in s} for s in r.get('states',[])]
 row['occupancy']=[{k:s[k] for k in ['idle','known','foreign'] if k in s} for s in r.get('latest_devices',[])]
 result[label]=row
print(json.dumps(result))
'''
record = json.loads(run_jump('python3 -', input_data=code.encode(), timeout=40))
base = Path('D:/project/moegaMoePod/benchMark测试/tilexr-mte3-pods-20261216')
base.mkdir(parents=True, exist_ok=True)
path = base / 'originalpair-observation-v1.json'
path.write_text(json.dumps(record, indent=2), encoding='utf-8')
record['evidence_saved'] = str(path)
print(json.dumps(record))
