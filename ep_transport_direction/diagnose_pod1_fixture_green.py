"""Read the saved POD1 fixture preparation result and existing original status."""
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ep16_smoke'))
from auth import run_jump

destination=Path('D:/project/moegaMoePod/benchMark测试/transport-direction-20261216')
p=destination/'pod1-prepared-v2.json'
if not p.exists():p=destination/'pod1-prepared-v1.json'
if p.exists():
    record=json.loads(p.read_text(encoding='utf-8'))
else:
    source='''import json
from pathlib import Path
p=Path('/dev/shm/ep-transport-pod1-fixture-4abdd6b8-v2/result.json')
if not p.exists():p=Path('/dev/shm/ep-transport-pod1-fixture-4abdd6b8-v1/result.json')
if p.exists():print(p.read_text())
else:print(json.dumps(dict(status='NO_FINAL_PREPARATION_RECEIPT',npu_started=False)))
'''
    record=json.loads(run_jump('python3 -',input_data=source.encode(),timeout=25))
record['diagnostic_read_only']=True
state=destination/'original-state-v1.json'
if state.exists():
    original=json.loads(state.read_text(encoding='utf-8'))
    record['original_task']={k:original[k] for k in ['phase','current','benchmark_status'] if k in original}
    record['original_task']['completed_cases']=len(original.get('cases',[]))
    if original.get('current'):
        current=original['current']
        assert current in ['original-urma-57to58-v1','original-mem-58to57-v1','original-urma-58to57-v1','original-mem-57to58-v1']
        observe="import json;from pathlib import Path;p=Path('/dev/shm/ep-transport-controller-4abdd6b8-"+current+"/status.json');r=json.loads(p.read_text()) if p.exists() else dict(phase='CONTROLLER_STARTING');print(json.dumps({k:r[k] for k in ['phase','npu_started','status','error'] if k in r}))"
        record['original_task']['controller']=json.loads(run_jump('python3 -',input_data=observe.encode(),timeout=25))
# Keep full saved build hashes in the private receipt; return needed runtime facts.
if 'build' in record:
    record['build']={k:record['build'][k] for k in ['revision','build_exit','status'] if k in record['build']}
(destination/'diagnose-pod1-fixture-v2.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(destination/'diagnose-pod1-fixture-v2.json')
print(json.dumps(record))
