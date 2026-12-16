"""Read the direct native reproduction's selection, progress and available case summaries only."""
import json
from pathlib import Path
import sys
folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
remote='''import json,time
from pathlib import Path
r=dict(read_only=True,new_benchmark_started=False,selection={},runs=[])
selection=Path('/dev/shm/tilexr-direct-selection-4abdd6b8-v1')
for name in ['status.json','result.json']:
 p=selection/name
 if p.exists():
  try:data=json.loads(p.read_text())
  except ValueError:continue
  r['selection'][name]={k:data[k] for k in ['phase','checked_at','selected','hosts','npu_started'] if k in data}
for suffixes in [(57,58),(58,59),(57,59)]:
 name='tilexr-direct-mem-%dto%d-v1'%suffixes
 root=Path('/dev/shm')/('tilexr-native-controller-'+name)
 if not root.exists():continue
 row=dict(name=name)
 for filename in ['status.json','result.json']:
  p=root/filename
  if not p.exists():continue
  try:data=json.loads(p.read_text())
  except ValueError:row[filename]=dict(phase='STATE_WRITE_IN_PROGRESS');continue
  item={k:data[k] for k in ['phase','status','npu_started','selected','error','ranks_verified','performance_contended','cases','cleanup'] if k in data}
  item['age_seconds']=round(time.time()-p.stat().st_mtime,1)
  if 'states' in data:
   item['nodes']=[dict(status=s.get('status'),exit=s.get('exit'),closed_ranks=len(s.get('closed',[])),
      cases=s.get('cases',[]),errors=s.get('errors',[])[:4]) for s in data['states']]
  if data.get('phase')=='WAITING_IDLE':
   item['occupancy']=[dict(idle=s['idle'],known=s['known'],busy=[d['device'] for d in s['devices'] if d['state']=='busy']) for s in data.get('latest_devices',[])]
  row[filename]=item
 r['runs'].append(row)
print(json.dumps(r))
'''
compile(remote,'observe-direct-native-run','exec')
result=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=25))
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
path=base/'direct-observation-v1.json'
path.write_text(json.dumps(result,indent=2),encoding='utf-8')
result['evidence_saved']=str(path)
print(json.dumps(result))
