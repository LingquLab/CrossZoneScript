import json,statistics
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-p3-ready-replica-sweep-8c9e19e-v1')
receipt=json.loads((root/'screen-receipt.json').read_text());assert receipt['status']=='PASS' and receipt['completed']==7 and receipt.get('active') is None
name='bs256-replicas16-timeline'
full=json.loads((root/(name+'-wave-ready-probe-summary.json')).read_text())
out=dict(read_only=True,device_launch=False,test_reexecuted=False,columns=full['columns'],wave_medians=full['wave_medians'],compute_columns=full['compute_columns'],compute_first_last=[full['compute_waves'][0],full['compute_waves'][-1]],tail_columns=full['tail_columns'],tail_medians=full['tail_medians'])
# Compare boundaries inside each rank/epoch, rather than subtracting unpaired medians.
raw=[json.loads(f.read_text()) for f in (root/name).glob('rank-*/bs-256-wave-p3-gate0-profile.json')];assert len(raw)==16
groups={}
for evidence in raw:
 for row in evidence['records']:groups.setdefault((row[1],row[0]),[]).append(row)
values=[]
for records in groups.values():
 coordinator=next(row for row in records if row[2]==9)
 senders=[row for row in records if 3<=row[2]<9]
 for wave in (0,7):
  off=16+24*wave
  begin=min(row[off+2] for row in senders if row[off+2])
  values.append((wave,(begin-coordinator[off+9])/1000))
out['partial_ready_to_first_clos_begin_us']={str(w):round(statistics.median(v for wave,v in values if wave==w),3) for w in (0,7)}
text=json.dumps(out,separators=(',',':'));assert len(text.encode())<=4096;print(text)
