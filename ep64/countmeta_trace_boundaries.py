"""Summarize existing metadata envelopes and observed sender boundaries only."""
import json,math,statistics
from pathlib import Path
ROOT=Path(r'C:\Users\l00654177\Desktop\URMA技术报告\megamoe')
CASES=[('a8e006d','ep64_bs256_a8e006d_countmeta_clockalign_timer'),('bea15bb','ep64_bs256_bea15bb_clockalign_timer')]
def describe(v):
 v=sorted(v);assert v;q=(len(v)-1)*.95;i=math.floor(q);j=math.ceil(q)
 return dict(count=len(v),mean=statistics.mean(v),median=statistics.median(v),min=v[0],max=v[-1],p95=v[i]+(v[j]-v[i])*(q-i))
reports=[]
for revision,directory in CASES:
 d=ROOT/directory;manifest=json.loads((d/'timer-manifest.json').read_text(encoding='utf-8'));assert manifest['revision'].startswith(revision)
 rows=[];spans=[]
 for item in manifest['files']:
  trace=json.loads((d/item['path']).read_text(encoding='utf-8'));events=trace['traceEvents'];rank=item['rank'];sample=item['sample']
  md=[e for e in events if e.get('ph')=='X' and e.get('name')=='AIV_METADATA'];assert len(md)==32
  lane0=[e for e in events if e.get('name')=='KERNEL_TIMING'];origin=min(e['ts'] for e in lane0)
  ends=[e['ts']+e['dur'] for e in md]
  first_ready=[];first_send=[]
  for core in range(32):
   m=next(e for e in md if e['tid']//6==core)
   source=[e for e in events if e.get('ph')=='X' and e.get('tid',-1)//6==core and e.get('name','').startswith('AIV_DISPATCH_SOURCE_WAIT_')]
   sends=[e for e in events if e.get('ph')=='X' and e.get('tid',-1)//6==core and e.get('name','').startswith(('AIV_DISPATCH_MTE_TOKEN_SEND_','AIV_DISPATCH_WRITE_ISSUE_'))]
   assert source and sends
   ready=min(e['ts']+e['dur'] for e in source);send=min(e['ts'] for e in sends)
   first_ready.append(ready);first_send.append(send)
   spans.append(dict(rank=rank,sample=sample,core=core,count_receiver_owner=core<6,metadata_duration_us=m['dur'],metadata_end_from_kernel_us=m['ts']+m['dur']-origin,first_source_ready_observed_from_kernel_us=ready-origin,first_send_from_kernel_us=send-origin,metadata_tail_after_first_ready_us=m['ts']+m['dur']-ready))
  rows.append(dict(rank=rank,sample=sample,metadata_end_spread_us=max(ends)-min(ends),first_ready_spread_us=max(first_ready)-min(first_ready)))
 summary=dict(revision=manifest['revision'],traces=len(rows),metadata_owner_cores_us=describe([x['metadata_duration_us'] for x in spans if x['count_receiver_owner']]),metadata_other_cores_us=describe([x['metadata_duration_us'] for x in spans if not x['count_receiver_owner']]),first_source_ready_observed_from_kernel_us=describe([x['first_source_ready_observed_from_kernel_us'] for x in spans]),first_send_from_kernel_us=describe([x['first_send_from_kernel_us'] for x in spans]),metadata_tail_after_first_ready_us=describe([x['metadata_tail_after_first_ready_us'] for x in spans]),metadata_end_spread_us=describe([x['metadata_end_spread_us'] for x in rows]),per_core=[dict(core=core,metadata_us=describe([x['metadata_duration_us'] for x in spans if x['core']==core]),source_ready_us=describe([x['first_source_ready_observed_from_kernel_us'] for x in spans if x['core']==core])) for core in range(32)])
 (d/'metadata-boundaries.json').write_text(json.dumps(dict(summary=summary,per_lane=spans,per_trace=rows),ensure_ascii=False,indent=2),encoding='utf-8')
 reports.append({k:v for k,v in summary.items() if k!='per_core'})
print(json.dumps(dict(scope='Read-only existing aligned timer JSONs; no NPU work',reports=reports,limitation='Source-ready is the receiver-side observation in AIV1, not the exact AIV0 publication instant. Local-MTE and all-peer variants differ in code, channels and dataflow; no isolated causal or steady performance claim.'),ensure_ascii=False))
