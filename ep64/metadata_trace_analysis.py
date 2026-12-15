"""Read existing Windows timer traces; no NPU launch or artifact mutation."""
import collections,csv,hashlib,json,math,statistics
from pathlib import Path
BASE=Path(r'C:\Users\l00654177\Desktop\URMA技术报告\megamoe')
def stats(v):
 v=sorted(v)
 if not v:return None
 q=(len(v)-1)*.95;i=math.floor(q);j=math.ceil(q)
 return dict(count=len(v),mean=statistics.mean(v),median=statistics.median(v),min=v[0],max=v[-1],p95=v[i]+(v[j]-v[i])*(q-i))
def span(e):return e['ts'],e['ts']+e.get('dur',e.get('args',{}).get('duration_us',0))
def analyze(folder,rev):
 root=BASE/folder;manifest=json.loads((root/'timer-manifest.json').read_text(encoding='utf-8'));assert manifest['revision']==rev and len(manifest['files'])==192
 rows=[];rounds=[];examples=[]
 for f in manifest['files']:
  path=root/f['path'];raw=path.read_bytes();assert hashlib.sha256(raw).hexdigest()==f['sha256']
  trace=json.loads(raw);meta=trace['metadata'];assert meta['timer_protocol']==11 and meta['clock_alignment'] is None
  events=trace['traceEvents'];fixed=[e for e in events if e.get('name')=='AIV_METADATA' and e.get('ph')=='X'];assert len(fixed)==32
  rank=f['rank'];sample=f['sample'];assert all(e['pid']==rank for e in fixed)
  bycore=collections.defaultdict(list)
  for e in events:
   if e.get('ph') in ('X','i') and isinstance(e.get('tid'),int):bycore[e['tid']//6].append(e)
  starts=[];ends=[];firsts=[];lasts=[]
  for e in fixed:
   core=e['tid']//6;begin,end=span(e);es=bycore[core];starts.append(begin);ends.append(end)
   source=[x for x in es if x.get('ph')=='X' and x['name'].startswith('AIV_DISPATCH_SOURCE_WAIT_')]
   sends=[x for x in es if x.get('ph')=='X' and x['name'].startswith(('AIV_DISPATCH_MTE_TOKEN_SEND_','AIV_DISPATCH_PACK_'))]
   posts=[x for x in es if x.get('ph')=='X' and x['name'].startswith(('AIV_DISPATCH_MTE_BARRIER_','AIV_DISPATCH_WRITE_ISSUE_'))]
   gmm=[x for x in es if x.get('ph')=='X' and x['name'].startswith('AIC_GMM1_ISSUE_')]
   assert source and sends and posts
   first=min(span(x)[0] for x in sends);last=max(span(x)[1] for x in posts);firsts.append(first);lasts.append(last)
   row=dict(rank=rank,sample=sample,core=core,metadata_begin_us=begin,metadata_end_us=end,metadata_duration_us=e['dur'],kernel_span_us=meta['kernel_span_us'],first_source_ready_observed_us=min(span(x)[1] for x in source),first_send_us=first,last_send_submit_or_mte_drain_us=last,first_routed_gmm1_us=min((span(x)[0] for x in gmm),default=None),first_send_before_metadata_end=first<end,last_send_before_metadata_end=last<end)
   rows.append(row)
   if rank==0 and core in (0,5,6,31):examples.append(row)
  rounds.append(dict(rank=rank,sample=sample,metadata_duration_us=stats([x['dur'] for x in fixed]),metadata_start_spread_us=max(starts)-min(starts),metadata_end_spread_us=max(ends)-min(ends),first_send_us=min(firsts),last_send_us=max(lasts),metadata_latest_end_us=max(ends),kernel_span_us=meta['kernel_span_us']))
 summary=dict(revision=rev,traces=192,metadata_spans=len(rows),metadata_duration_us=stats([x['metadata_duration_us'] for x in rows]),prefix_owner_cores_0_to_5_duration_us=stats([x['metadata_duration_us'] for x in rows if x['core']<6]),other_cores_duration_us=stats([x['metadata_duration_us'] for x in rows if x['core']>=6]),kernel_span_us=stats([x['kernel_span_us'] for x in rounds]),metadata_start_spread_us=stats([x['metadata_start_spread_us'] for x in rounds]),metadata_end_spread_us=stats([x['metadata_end_spread_us'] for x in rounds]),fraction_of_metadata_spans_with_first_send_already_started=sum(x['first_send_before_metadata_end'] for x in rows)/len(rows),fraction_with_all_own_sends_already_submitted=sum(x['last_send_before_metadata_end'] for x in rows)/len(rows),metadata_duration_over_trace_kernel_span=stats([x['metadata_duration_us']/x['kernel_span_us'] for x in rows]),per_round=[dict(sample=s,metadata_duration_us=stats([x['metadata_duration_us'] for x in rows if x['sample']==s]),kernel_span_us=stats([x['kernel_span_us'] for x in rounds if x['sample']==s])) for s in range(3)],rank0_examples=examples,worst_spans=sorted(rows,key=lambda r:r['metadata_duration_us'],reverse=True)[:3])
 return summary,rows,rounds
reports=[]
for folder,rev in [('ep64_bs256_bea15bb_allpeer_sendfirst','bea15bb9341cda88e177afe42da6c649d3a7a3ea'),('ep64_bs256_d6992f3_localmte_sendfirst','d6992f370fd31989fb9dc2de271edc1418dbe4bd')]:
 summary,rows,rounds=analyze(folder,rev);reports.append(summary)
 out=BASE/folder
 (out/'metadata-analysis.json').write_text(json.dumps(dict(summary=summary,per_trace=rounds),ensure_ascii=False,indent=2),encoding='utf-8')
 with (out/'metadata-per-core.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
print(json.dumps(dict(status='PASS',scope='Existing 384 rank-relative timer JSONs only; no kernel launch and no performance rerun',reports=reports),ensure_ascii=False))
