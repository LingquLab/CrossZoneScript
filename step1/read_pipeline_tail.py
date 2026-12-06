"""Read existing same-iteration core timestamps; never rerun the profiler."""
import collections,json,statistics as st
from pathlib import Path
root=Path('/root/deepep-build-validation/ubx-ep16-combine-direct-pipeline-profile-0ddba26-host188-v1/pipeline-stage-profile-1796577936558327353')
data=json.loads((root/'results.json').read_text());out={'read_only':True,'new_device_launch':False,'unit':'us','cases':{}}
for bs in (32,64,128):
 rank=data[f'plain_bs{bs}']['slow_rank'];files=list((root/'traces'/f'diag_bs{bs}'/f'rank_{rank:03d}').glob('stage-cube.json'));assert len(files)==1
 cube=json.loads(files[0].read_text());end=max(r[1] for bank in cube for r in bank if r[0]==1)
 percore={c:collections.defaultdict(list) for c in range(24,56)};values=collections.defaultdict(list);owners=collections.Counter()
 for g in range(end-9,end+1):
  rows=cube[g%64];assert all(r[:3]==[1,g,rank] for r in rows)
  t0=min(r[6] for r in rows);lastRaw=max(r[41] for r in rows if r[41]);critical=max(range(56),key=lambda c:rows[c][14]);q=rows[critical];owners[str(critical)]+=1
  for c in range(24,56):
   r=rows[c]
   for k,v in [('last_raw_rel',r[41]-t0),('recv_exit_rel',r[13]-t0),('state_exit_rel',r[14]-t0),('state_write',r[14]-r[13]),('clear_issue',r[28])]:
    percore[c][k].append(v/1000)
  values['last_raw_max_rel'].append((lastRaw-t0)/1000)
  values['last_state_max_rel'].append((q[14]-t0)/1000)
  values['last_raw_max_to_last_state'].append((q[14]-lastRaw)/1000)
  values['critical_state_write'].append((q[14]-(q[13] if critical>=24 else q[11]))/1000)
  if critical>=24 and q[41]:values['critical_last_raw_to_recv_exit'].append((q[13]-q[41])/1000)
 triples={k:[round(f([st.mean(percore[c][k]) for c in percore]),3) for f in (min,st.median,max)] for k in percore[24]}
 out['cases'][str(bs)]={'rank':rank,'core_min_med_max':triples,'same_iteration_means':{k:round(st.mean(v),3) for k,v in values.items()},'critical_core_histogram':dict(owners)}
print(json.dumps(out,separators=(',',':')))
