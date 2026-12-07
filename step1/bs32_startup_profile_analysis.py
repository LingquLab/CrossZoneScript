"""Last10 scalar-observed Direct stages. Intervals may overlap pipe activity."""
import csv
import statistics as st
from pathlib import Path
W=dict(schema=0,gen=1,rank=2,core=3,bs=4,send_cores=5,entry=6,prepared=7,
 send_begin=8,send_end=9,help_begin=10,help_end=11,recv_begin=12,recv_end=13,
 state_end=14,export=15,credit=16,credit_calls=17,metadata=18,flush=19,flush_calls=20,
 drain=21,probe=22,empty_probe=23,probe_calls=24,empty_calls=25,reduce=26,reduce_calls=27,
 clear=28,request=29,response=30,help_wait=31,recv_init=32,first_ready=33,first_send=34,last_send=35,queue=36,wire_wait=37,send_init=38,input_wait=39,first_flag=40,last_raw=41,row_count=42,entry_read=43,prefetch=44)
def triple(values):return [round(f(values),3) for f in (min,st.median,max)]
def pipes(path):
 result={}
 for p in sorted(Path(path).rglob('kernel_details.csv')):
  with p.open(encoding='utf-8-sig',newline='') as f:
   rows=[r for r in csv.DictReader(f) if any('combine_ep16_direct_jit' in str(v) for v in r.values())]
  if not rows:continue
  assert len(rows)==50
  for key in rows[0]:
   if not any(s in key.lower() for s in ('vec','scalar','mte','stall')):continue
   try:result[key]=round(st.mean(float(r[key].strip().rstrip('%')) for r in rows[40:50]),4)
   except (ValueError,AttributeError):pass
  break
 return result

def record(cube,rank,bs,send_cores,durations):
 end=max(r[1] for bank in cube for r in bank if r[0]==1)
 cores=[{} for _ in range(56)];envelopes=[];last_send=[];tails=[];critical_cores={};raw_maxima=[];state_maxima=[];critical_writes=[]
 for generation in range(end-9,end+1):
  rows=cube[generation%64]
  for c,row in enumerate(rows):
   assert row[:6]==[1,generation,rank,c,bs,send_cores],(generation,c,row[:6])
  t0=min(r[6] for r in rows);critical=max(range(56),key=lambda c:rows[c][14])
  raw=max(r[41] for r in rows[send_cores:]);state=rows[critical][14]
  tails.append((state-raw)/1000);raw_maxima.append((raw-t0)/1000);state_maxima.append((state-t0)/1000)
  critical_cores[str(critical)]=critical_cores.get(str(critical),0)+1
  critical_writes.append((rows[critical][14]-(rows[critical][11] if critical<send_cores else rows[critical][13]))/1000)
  envelopes.append((max(r[14] for r in rows)-min(r[6] for r in rows))/1000)
  last_send.append((max(r[9] for r in rows[:send_cores])-min(r[6] for r in rows))/1000)
  for c,row in enumerate(rows):
   def at(key):return row[W[key]]
   def span(a,b):return (at(a)-at(b))/1000
   d={'init':span('prepared','entry'),'state_end_rel':span('state_end','entry')}
   for key in ('credit','metadata','flush','drain','probe','empty_probe','reduce','clear','request','response','help_wait','recv_init','queue','wire_wait','send_init','input_wait','row_count','entry_read','prefetch'):
    d[key]=at(key)/1000
   for key in ('credit_calls','flush_calls','probe_calls','empty_calls','reduce_calls'):d[key]=at(key)
   if c<send_cores:
    d.update(send=span('send_end','send_begin'),help=span('help_end','help_begin'),release_issue=span('send_begin','prepared'))
    if at('first_send'):
     d.update(first_send_rel=span('first_send','entry'),last_send_rel=span('last_send','entry'),send_issue_span=span('last_send','first_send'))
   else:d.update(recv=span('recv_end','recv_begin'))
   if at('first_ready'):d['first_ready_rel']=span('first_ready','entry')
   if at('first_flag'):d['first_flag_rel']=span('first_flag','entry')
   if at('last_raw'):d['last_raw_rel']=span('last_raw','entry')
   for key,value in d.items():cores[c].setdefault(key,[]).append(value)
 roles={}
 for role,indices in [('send',range(send_cores)),('recv',range(send_cores,56))]:
  keys=set().union(*(set(cores[c]) for c in indices))
  roles[role]={k:triple([st.mean(cores[c][k]) for c in indices if k in cores[c]]) for k in sorted(keys)}
 return dict(rank=rank,iterations=[40,49],generations=[end-9,end],tick_hz=1000000000,
  critical=dict(last_raw_max_rel_us=round(st.mean(raw_maxima),3),last_state_max_rel_us=round(st.mean(state_maxima),3),tail_after_last_raw_us=round(st.mean(tails),3),critical_state_write_us=round(st.mean(critical_writes),3),core_counts=critical_cores),
  envelope_us=st.mean(envelopes),last_send_rel=st.mean(last_send),kernel10_us=st.mean(durations[40:50]),roles=roles)
