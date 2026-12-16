"""Read both existing direction batches and their saved controller stages."""
import json
from pathlib import Path
import re
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ep16_smoke'))
from auth import run_jump

destination=Path('D:/project/moegaMoePod/benchMark测试/transport-direction-20261216')
records=[];names=[]
for filename in ['original-fixed-state-v2.json','pod1-state-v2.json']:
    p=destination/filename
    if not p.exists():
        records.append(dict(file=filename,phase='NOT_STARTED'));continue
    for attempt in range(3):
        try:r=json.loads(p.read_text(encoding='utf-8'));break
        except json.JSONDecodeError:
            if attempt==2:raise
            time.sleep(0.1)
    r['file']=filename
    if r.get('current'):
        name=r['current']
        assert re.fullmatch(r'(original|pod1)-(urma|mem)-(57to58|58to57|55to56|56to55)-v2',name)
        names.append(name)
    records.append(r)
remote='''import json,time
from pathlib import Path
names=NAMES
rows=[]
for name in names:
 p=Path('/dev/shm/ep-transport-controller-4abdd6b8-'+name+'/status.json')
 if not p.exists():rows.append(dict(case=name,phase='CONTROLLER_STARTING'));continue
 for attempt in range(3):
  try:r=json.loads(p.read_text());break
  except json.JSONDecodeError:
   if attempt==2:r=dict(phase='STATE_WRITE_IN_PROGRESS')
   else:time.sleep(0.1)
 row=dict(case=name,age_seconds=round(time.time()-p.stat().st_mtime,1))
 row.update({k:r[k] for k in ['phase','status','npu_started','error','performance_contended','interference_observed'] if k in r})
 if r.get('phase')=='WAITING_IDLE':
  row['occupancy']=[dict(node=i,idle=d['idle'],known=d['known'],busy_devices=[x['device'] for x in d['devices'] if x['state']=='busy']) for i,d in enumerate(r.get('latest_devices',[]))]
 rows.append(row)
print(json.dumps(rows))
'''.replace('NAMES',repr(names))
controllers=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=25)) if names else []
record=dict(read_only=True,new_benchmark_started=False,batches=records,controllers=controllers)
(destination/'active-batches-observation.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
print(json.dumps(record))
