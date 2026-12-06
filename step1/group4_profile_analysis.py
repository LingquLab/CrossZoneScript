"""Scalar-observed last10 role stages, common per-iteration local time origin."""
import csv,statistics as st
from pathlib import Path
COUNTERS={'credit':12,'metadata':13,'pipe_init':14,'input_issue':15,'pack_issue':16,'slot_wait':17,'drain_call':18,'probe':19,'empty_probe':20,'read_raw':21,'vector_issue':22,'partial_call':23,'clear_issue':24,'tasks':29,'packets':30,'probes':31,'empty_probes':32,'raw_packets':33,'partials':34,'plan':35}
def triple(values):return [round(f(values),3) for f in (min,st.median,max)]
def pipes(path):
 for p in sorted(Path(path).rglob('kernel_details.csv')):
  with p.open(encoding='utf-8-sig',newline='') as f:rows=[r for r in csv.DictReader(f) if any('combine_ep16_group4_jit' in str(v) for v in r.values())]
  if not rows:continue
  assert len(rows)==50
  result={}
  for k in rows[0]:
   if not any(s in k.lower() for s in ('vec','scalar','mte','stall')):continue
   try:result[k]=round(st.mean(float(r[k].strip().rstrip('%')) for r in rows[40:50]),4)
   except (ValueError,AttributeError):pass
  return result
 return {}
def record(cube,rank,bs,durations):
 end=max(r[1] for bank in cube for r in bank if r[0]==1)
 cores=[{} for _ in range(56)];envelope=[];finishes=[]
 for generation in range(end-9,end+1):
  rows=cube[generation%64];t0=min(r[6] for r in rows)
  for c,row in enumerate(rows):
   role=0 if c<24 else (1 if c<40 else 2)
   assert row[:6]==[1,generation,rank,c,bs,role]
   assert row[6]<=row[7]<=row[8]<=row[9]<=row[10]<=row[11]
   values={'total':(row[9]-row[8])/1000,'init':(row[8]-row[6])/1000,'state_write':(row[10]-row[9])/1000,'finish_rel':(row[9]-t0)/1000}
   for k,i in COUNTERS.items():values[k]=row[i] if k in ('tasks','packets','probes','empty_probes','raw_packets','partials') else row[i]/1000
   for k,i in [('first_ready_rel',25),('last_ready_rel',26),('first_send_rel',27),('last_send_rel',28)]:
    if row[i]:values[k]=(row[i]-t0)/1000
   for k,v in values.items():cores[c].setdefault(k,[]).append(v)
  envelope.append((max(r[10] for r in rows)-t0)/1000)
  finishes.append([(max(r[9] for r in rows[a:b])-t0)/1000 for a,b in ((0,24),(24,40),(40,56))])
 roles={}
 for name,indices in [('send',range(24)),('group',range(24,40)),('final',range(40,56))]:
  keys=set().union(*(set(cores[c]) for c in indices))
  roles[name]={k:triple([st.mean(cores[c][k]) for c in indices if k in cores[c]]) for k in sorted(keys)}
 return dict(rank=rank,iterations=[40,49],generations=[end-9,end],tick_hz=1000000000,envelope_us=st.mean(envelope),kernel10_us=st.mean(durations[40:50]),role_finish_max_means=[round(st.mean(v[i] for v in finishes),3) for i in range(3)],roles=roles)
