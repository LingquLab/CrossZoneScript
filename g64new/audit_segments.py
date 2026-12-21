"""Read saved segment totals; never subtract Realign wall as overhead."""
from settings import load_request,evidence_dir
import json,re,statistics
args,config=load_request();e=evidence_dir(config)
def quant(v):
 s=sorted(v);return dict(min=s[0],median=statistics.median(s),p95=s[min(len(s)-1,int(.95*len(s)))],max=s[-1])
base=None
for case in args['cases']:
 label=case['label'];summary=json.loads((e/'cases'/(label+'-summary.json')).read_text())
 assert summary['status']=='PASS'
 k=case['segment_k'];n=case['iterations'];m=(n-1)//k if k else 0
 means=summary['timing'][0]['max_rank_wall_us'];shift={};wall=[];tail=[]
 for log in (e/'cases'/label).glob('rank*.log'):
  for line in log.read_text().splitlines():
   if line.startswith('SEGMENT_BOUNDARY '):
    fields=dict(re.findall(r'(\w+)=([^ ]+)',line));key=(int(fields['rank']),int(fields['batch']))
    shift[key]=shift.get(key,0)+float(fields['shift_us']);wall.append(float(fields['realign_wall_us']))
   if line.startswith('SEGMENT_END '):
    fields=dict(re.findall(r'(\w+)=([^ ]+)',line));tail.append(float(fields['final_excess_us']))
 average=statistics.median(means)
 if k==0:base=average
 assert base is not None
 period=sum([int(case['scan_plan'].split(',')[2]),3*int(case['scan_plan'].split(',')[3])])
 h=args['hccl_reference_us']
 result=dict(label=label,K=k,iterations=n,boundaries=m,median_batch_wall_us_per_iteration=average,H_us=h,P_us=period,boundary_budget_us=n*(h-period)/m if m else None,observed_total_wall_delta_vs_K0_us=n*(average-base),net_delta_per_boundary_vs_K0_us=n*(average-base)/m if m else None,tail_excess_us=quant(tail),note='Separate MPI launches; diagnostic total-wall comparison. Realign wall contains drain, is not net overhead and is not subtracted.')
 if wall:result.update(realign_wall_us_including_drain=quant(wall),sum_reference_shifts_per_rank_batch_us=quant(list(shift.values())))
 (e/(label+'-segment-audit.json')).write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
