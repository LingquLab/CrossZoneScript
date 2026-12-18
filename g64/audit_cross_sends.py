# Copyright (c) 2026 TileXR Project.
# 离线剔除机内快速路径，按物理跨机且有CQ的发送重算逻辑组跨度，不运行NPU。
from connection import root,evidence
import argparse,json,sys,math
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True);args=json.loads(p.parse_args().args_file.read_text())
sys.path.insert(0,str(evidence/'sdk/tools/profiling/python'))
from tilexr_profiling.records import load_record_files
def stats(values):
 v=sorted(values)
 def quantile(p):
  if not v:return None
  x=(len(v)-1)*p;a=int(x);b=math.ceil(x);return v[a]+(v[b]-v[a])*(x-a)
 return {'n':len(v),'median_us':quantile(.5),'p95_us':quantile(.95),'max_us':max(v) if v else None}
result=[]
for label in args.get('labels',['checked-interleave-free-profile']):
 case=json.loads((evidence/'cases'/(label+'-summary.json')).read_text())['case'];mode=int(case.get('interleave',0))
 def group(rank,peer):
  a=(rank%8)*8+rank//8 if mode==1 else rank;b=(peer%8)*8+peer//8 if mode==1 else peer;d=min((a-b)%64,(b-a)%64)
  if mode==2:d={2:10,10:2,6:14,14:6,3:19,19:3,5:21,21:5,4:28,28:4}.get(d,d)
  return (d-1)//8
 for ordinal in range(4):
  expected=json.loads((evidence/'cases'/(label+'-expected')/(str(ordinal)+'.json')).read_text());cap=evidence/'profile-evidence'/label/'profile'/expected['capture_id']
  files=load_record_files([cap/('rank-%d.records.bin'%r) for r in range(64)])
  sends={r:{g:{route:[] for route in [0,1]} for g in range(4)} for r in range(64)};gaps={g:{route:[] for route in [0,1]} for g in range(1,4)};percore=[]
  for f in files:
   for stream in f.streams:
    rank=stream.id>>16;lane=stream.id&65535
    if lane>=32:continue
    route=lane//16;values={rec.event_id:rec.timestamp for rec in stream.records};cq={g:[] for g in range(4)};local_sends={g:[] for g in range(4)}
    for peer in range(64):
     if peer==rank:continue
     g=group(rank,peer);begin=values.get(2000+2*peer);end=values.get(2001+2*peer);cqend=values.get(3001+2*peer)
     if cqend is not None:cq[g].append(cqend)
     if peer//8==rank//8 or begin is None or end is None:continue
     assert cqend is not None and 3000+2*peer in values,'cross-node send without CQ'
     item={'peer':peer,'begin':begin,'end':end,'cq_end':cqend,'lane':lane}
     sends[rank][g][route].append(item);local_sends[g].append(item)
    for g in range(1,4):
     if local_sends[g]:
      assert cq[g-1],'no previous-group CQ for selected same core'
      delta=(min(x['begin'] for x in local_sends[g])-max(cq[g-1]))/1000;gaps[g][route].append(delta);percore.append({'rank':rank,'core':lane,'route':route,'group':g,'previous_group_same_core_cq_to_send_us':delta})
  spans={};rankrows=[]
  for g in range(4):
   merged=[];routes={route:[] for route in [0,1]}
   for rank in range(64):
    all_items=[];row={'rank':rank,'group':g}
    for route in [0,1]:
     items=sends[rank][g][route];assert len(items)==14,(label,ordinal,rank,g,route,len(items));all_items+=items
     span=(max(x['end'] for x in items)-min(x['begin'] for x in items))/1000;routes[route].append(span);row['route'+str(route)+'_send_span_us']=span
    assert len(all_items)==28
    span=(max(x['end'] for x in all_items)-min(x['begin'] for x in all_items))/1000;merged.append(span);row['merged_send_span_us']=span;row['cross_node_send_count']=28;rankrows.append(row)
   spans[str(g)]={'route0':stats(routes[0]),'route1':stats(routes[1]),'merged':stats(merged)}
  summary={'label':label,'capture':expected['capture_id'],'ordinal':ordinal,'selected':'physical peer//8 != rank//8 and matching CQ exists','cross_node_sends_per_rank_group':28,'spans':spans,'previous_group_same_core_cq_to_send':{str(g):{str(route):stats(values) for route,values in grouped.items()} for g,grouped in gaps.items()}}
  (cap/'cross-node-send-analysis.json').write_text(json.dumps(dict(summary,per_rank=rankrows,per_core=percore),indent=2));result.append(summary)
(evidence/'cross-node-send-summary.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
