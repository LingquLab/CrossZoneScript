"""Read saved RTT preparation/selection/controller checkpoints without starting or stopping ranks."""
import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent.parent/'ep16_smoke'))
from auth import run_jump
code='''import json
from pathlib import Path
result=dict(read_only=True,new_benchmark_started=False)
for label,relative in [
 ('prepare','tilexr-rtt512-prepare-4abdd6b8-v1/result.json'),
 ('selection','tilexr-rtt512-select-4abdd6b8-v1/selection.json'),
 ('controller','tilexr-native-controller-rtt512-57to58-v1/status.json')]:
 p=Path('/dev/shm')/relative
 if not p.exists():result[label]=dict(exists=False);continue
 r=json.loads(p.read_text())
 result[label]={k:r[k] for k in ['phase','status','npu_started','build_exit','selected','hosts','errors','error','performance_contended','cleanup'] if k in r}
 result[label]['exists']=True
 if label=='controller':result[label]['nodes']=[{k:s[k] for k in ['node','status','exit','reason','error'] if k in s} for s in r.get('states',[])]
print(json.dumps(result))
'''
r=json.loads(run_jump('python3 -',input_data=code.encode(),timeout=30))
print(json.dumps(r))
