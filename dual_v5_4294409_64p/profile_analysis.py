"""Summarize native intervals without adding overlapping work across cores."""
from collections import defaultdict

def union(intervals):
 intervals=sorted((a,b) for a,b in intervals if b>a)
 if not intervals:return 0
 total=0;a,b=intervals[0]
 for x,y in intervals[1:]:
  if x>b:total+=b-a;a,b=x,y
  else:b=max(b,y)
 return total+b-a

def summarize(events):
 families=defaultdict(list)
 for e in events:families[e[3]].append(e)
 kernels=families['KERNEL_TIMING'];first=min(e[5] for e in kernels);last=max(e[6] for e in kernels)
 aic=max((e for e in kernels if e[2]=='AIC'),key=lambda e:e[6]);core=aic[1];start,end=aic[5:7]
 mapping={'AIC_METADATA_WAIT':'metadata_wait','AIC_GMM1_WAIT':'dispatch_input_wait','AIC_GMM2_WAIT':'gmm2_input_wait','AIC_GMM1_ISSUE':'gmm1_pipeline','AIC_SHARED_GMM1_ISSUE':'gmm1_pipeline','AIC_GMM2_ISSUE':'gmm2_pipeline','AIC_SHARED_GMM2_ISSUE':'gmm2_pipeline','AIC_END_SYNC':'end_sync'}
 intervals=[(max(start,e[5]),min(end,e[6]),mapping[e[3]]) for e in events if e[1]==core and e[2]=='AIC' and e[3] in mapping]
 points=sorted({start,end,*[x for a,b,_ in intervals for x in (a,b) if start<=x<=end]})
 parts=defaultdict(int);overlap=0
 for a,b in zip(points,points[1:]):
  active=[kind for x,y,kind in intervals if x<=a and b<=y]
  if len(active)>1:overlap+=b-a
  parts[active[0] if active else 'other_in_aic_lane']+=b-a
 rows=[]
 for name,values in sorted(families.items()):
  first_event=min(e[5] for e in values);last_event=max(e[6] for e in values)
  lanes=defaultdict(list)
  for e in values:lanes[(e[1],e[2])].append((e[5],e[6]))
  rows.append(dict(family=name,events=len(values),first_us=(first_event-first)/1000,last_us=(last_event-first)/1000,envelope_us=(last_event-first_event)/1000,rank_union_us=union([(e[5],e[6]) for e in values])/1000,max_lane_union_us=max(union(v) for v in lanes.values())/1000))
 return dict(kernel_span_us=(last-first)/1000,last_finishing_aic_core=core,aic_lane_duration_us=(end-start)/1000,aic_lane_overlap_us=overlap/1000,aic_partition_us={k:v/1000 for k,v in parts.items()},other_core_entry_and_tail_us=((last-first)-(end-start))/1000,families=rows)
