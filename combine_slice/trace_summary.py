"""Existing v11 system-counter trace summary; capacities supplied by caller."""
def summarize(events, alignment, bs, rank):
 from collections import defaultdict
 offset=alignment['offset_cycles'];origin=alignment['reference_cycle']
 families=defaultdict(list);lanes=defaultdict(lambda:defaultdict(list))
 for event in events:
  _,core,lane,family,index,start,end,*_=event
  interval=((start+offset-origin)/1000,(end+offset-origin)/1000)
  families[family].append(interval);lanes[(core,lane)][family].append(interval)
 def union(rows):
  total=0;last=None
  for start,end in sorted(rows):
   total+=max(0,end-max(start,last if last is not None else start));last=max(end,last if last is not None else end)
  return total
 result={}
 for family,rows in families.items():
  result[family]={'count':len(rows),'first_us':min(a for a,b in rows),'last_us':max(b for a,b in rows),
       'span_us':max(b for a,b in rows)-min(a for a,b in rows),'union_us':union(rows),
       'max_event_us':max(b-a for a,b in rows),'max_lane_sum_us':max(sum(b-a for a,b in record.get(family,[])) for record in lanes.values())}
 waits=[]
 for (core,lane),record in lanes.items():
  if lane=='AIC':waits.append({'core':core,'metadata_us':union(record.get('AIC_METADATA_WAIT',[])),
    'gmm1_us':union(record.get('AIC_GMM1_WAIT',[])),'both_us':union(record.get('AIC_METADATA_WAIT',[])+record.get('AIC_GMM1_WAIT',[]))})
 required=['KERNEL_TIMING','AIV_METADATA','AIC_METADATA_WAIT','AIC_GMM1_WAIT','AIC_GMM1_ISSUE','AIC_GMM2_ISSUE',
           'AIV_GMM1_PROLOGUE_ISSUE','AIV_GMM2_PROLOGUE_ISSUE','AIV_COMBINE_WAIT','AIV_COMBINE_URMA_SEND',
           'AIV_REDUCE_ISSUE','AIC_END_SYNC','AIV_OUTPUT_SYNC']
 assert all(f in result for f in required),'MISSING_TRACE_FAMILY'
 return {'bs':bs,'rank':rank,'timer':1,'capacity':1024,'clock_reference':origin,'offset_cycles':offset,
         'clock_error_bound_us':alignment['error_bound_cycles']/1000,'release_skew_us':alignment['release_skew_cycles']/1000,
         'families':result,'worst_aic_wait':max(waits,key=lambda row:row['both_us'])}
