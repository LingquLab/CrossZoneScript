"""Subtract within rank first; then aggregate across ranks. No hardware access."""
from settings import load_request,evidence_dir
import json,re,statistics
args,config=load_request();e=evidence_dir(config)
def quant(v):
 s=sorted(v);return dict(min=s[0],median=statistics.median(s),p95=s[min(len(s)-1,int(len(s)*.95))],max=s[-1])
for case in args['cases']:
 label=case['label'];data={};starts={}
 for log in (e/'cases'/label).glob('rank*.log'):
  for line in log.read_text().splitlines():
   m=re.match(r'SPARSE rank=(\d+) batch=(\d+) n=(\d+) elapsed_us=([\d.e+\-]+) period_us=(\d+)',line)
   if m:
    r,b,n=int(m[1]),int(m[2]),int(m[3]);data.setdefault((b,r),{})[n]=(float(m[4]),float(m[5]))
   m=re.match(r'DIAG_START rank=(\d+) batch=(\d+) before_timed_from_B_us=([\d.e+\-]+) before_timed_from_next_deadline_us=([\d.e+\-]+)',line)
   if m:starts.setdefault(int(m[2]),{})[int(m[1])]=dict(from_B_us=float(m[3]),from_first_deadline_us=float(m[4]))
 batches=[]
 for b in sorted({key[0] for key in data}):
  batch=[data[(b,r)] for r in range(64)];stages=[]
  plan=case['scan_plan'].split(';')[b//case.get('batches',7)].split(',')
  first,gap=float(plan[2]),float(plan[3]);g3=first+2*gap
  assert len(starts.get(b,{}))==64
  for n,prev in [(1,0),(2,1),(5,2),(10,5),(20,10)]:
   assert all(n in row for row in batch)
   elapsed=[row[n][0] for row in batch]
   lower=[starts[b][r]['from_B_us']+batch[r][n][0]-(n+1)*batch[r][n][1] for r in range(64)]
   absolute=dict(completion_minus_next_G0_lower_bound_us=quant(lower),next_G3_offset_us=g3,lower_bound_excess_over_next_G3_us=quant([v-g3 for v in lower]),ranks_lower_bound_past_next_G3=[r for r,v in enumerate(lower) if v>g3])
   if n==1:stages.append(dict(n=1,first_iteration_elapsed_us=quant(elapsed),**absolute));continue
   drift=[row[n][0]-row[1][0]-(n-1)*row[n][1] for row in batch]
   segment=[row[n][0]-row[prev][0]-(n-prev)*row[n][1] for row in batch]
   stages.append(dict(n=n,from_first_excess_us=quant(drift),segment_from=prev,segment_excess_us=quant(segment),**absolute))
  batches.append(dict(batch=b,before_timed_minus_first_deadline_us=quant([v['from_first_deadline_us'] for v in starts[b].values()]),stages=stages))
 result=dict(label=label,batches=batches,scope='Sparse diagnostic host driver; no per-round sync; all differences formed within rank before quantiles; first timed round separate; timestamp precedes event origin by an unmeasured nonnegative gap, so absolute completion offsets are lower bounds; cross-clock model/ACL error remains unbounded here and threshold crossings need margins; events do not establish G3 Ready.')
 (e/(label+'-sparse-audit.json')).write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
