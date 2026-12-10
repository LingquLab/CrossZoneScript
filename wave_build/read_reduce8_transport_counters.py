"""Read existing Reduce8 diagnostic counters; no test replay."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
CODE=r'''
import json,statistics
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-ready16-sdk-w16-3e6632c-build-v1/reduce8-ready16-timeline-idle-v1')
s=json.loads((root/'receipt.json').read_text());assert s['status']=='PASS'
files=list((root/'bs256-w32-trace').glob('rank-*/bs-256-wave-p3-gate0-profile.json'));assert len(files)==16
rows=[]
for f in files:
 d=json.loads(f.read_text());assert d['schema']==6
 rows.extend(d['records'])
def med(xs):return round(statistics.median(xs),3)
result=dict(read_only=True,device_launch=False,test_reexecuted=False,revision=s['revision'],fm_columns=['send_wave_span_sum_us','payload_wait_us','marker_submit_us','marker_wait_us','publish_calls'],fm={})
for core in range(3):
 rs=[r for r in rows if r[2]==core]
 result['fm'][str(core)]=[med([sum(r[16+w*24+1]-r[16+w*24] for w in range(8))/1000 for r in rs])]+[med([r[i]/1000 for r in rs]) for i in (8,9,10)]+[med([r[11] for r in rs])]
result['partial_issue_to_marker_columns']=['wave','median_per_core_us','median_rank_epoch_max_us']
result['partial_issue_to_marker']=[]
for w in (0,7):
 groups={};vals=[];off=16+w*24
 for r in rows:
  if r[2]>9 and r[off+18]>0:
   delta=(r[off+5]-r[off+4])/1000;vals.append(delta);groups.setdefault((r[1],r[0]),[]).append(delta)
 result['partial_issue_to_marker'].append([w,med(vals),med([max(v) for v in groups.values()])])
result['accounting']='Per-core inclusive cycle counters; send span includes publication. Marker wait may include queued payload writes. Medians are not additive critical-path costs.'
print(json.dumps(result,separators=(',',':')))
'''
if __name__=='__main__':
 ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
 q=subprocess.run([*ssh,'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
 Path('reduce8-counters.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Saved counter read failed'
 assert len(q.stdout.encode())<=4096
 print(q.stdout.strip())
