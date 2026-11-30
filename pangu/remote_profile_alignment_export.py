"""Derive a sanitized Perfetto focus trace and cross-rank statistics from saved CANN profiles."""
import base64
import collections
from decimal import Decimal
import gc
import hashlib
import json
import pathlib
import re
import zlib

capture=pathlib.Path.home()/'work/pangu_pr228_clock/ma-2/deebdd77e64624c16719b6745fce90d7e8b6ba04/model-profile-20261129-165456'
destination=capture/'alignment_analysis_v1'
destination.mkdir(exist_ok=True)
task_types={'KERNEL_AIVEC','KERNEL_AICORE','KERNEL_MIX_AIC','KERNEL_MIX_AIV'}
def ts(event): return Decimal(str(event['ts']))
def end(event): return ts(event)+Decimal(str(event.get('dur',0)))
def compact(event):
 return {'name':event['name'],'ts_us':str(ts(event)),'duration_us':str(Decimal(str(event.get('dur',0)))),
         'stream':event.get('tid'),'task_type':event.get('args',{}).get('Task Type')}
def spread(values):
 return float(max(Decimal(str(v)) for v in values)-min(Decimal(str(v)) for v in values))
all_events=[]
summaries=[]
rank_rows=[]
for mode_index,mode in enumerate(('barrier','clock')):
 result=json.loads((capture/mode/'result.json').read_text())
 assert result['exit_code']==0 and not result['timed_out'] and result['termination_confirmed']
 files=sorted((capture/mode/'profiler').rglob('trace_view.json'))
 assert len(files)==8
 rows=[]
 selected=[]
 ranks=[]
 for path in files:
  rank=int(re.search(r'/rank_(\d+)_',str(path)).group(1))
  ranks.append(rank)
  obj=json.loads(path.read_text())
  events=obj['traceEvents'] if isinstance(obj,dict) else obj
  scopes=[e for e in events if e.get('ph')=='X' and str(e.get('name','')).startswith('alignment/interval/')]
  kernels=sorted([e for e in events if e.get('ph')=='X' and e.get('args',{}).get('Task Type') in task_types],key=ts)
  assert len(scopes)==2, (mode,rank,len(scopes))
  for scope in scopes:
   step=int(scope['name'].rsplit('_',1)[1])
   after=[e for e in kernels if ts(e)>=end(scope)]
   assert after and ts(after[0])-end(scope)<100000
   first=after[0]
   stream=first['tid']
   following=[e for e in after if e['tid']==stream][:24]
   assert following
   clocks=[e for e in kernels if e['name']=='TileXRClockSleepUntilTickKernel' and ts(scope)<=ts(e)<end(scope)]
   barriers=[e for e in events if e.get('ph')=='X' and str(e.get('name','')).startswith('alignment/barrier/')
             and ts(scope)<=ts(e)<end(scope)]
   row={'mode':mode,'rank':rank,'step':step,'interval':compact(scope),'first_model_kernel':compact(first),
        'barrier_scopes':[compact(e) for e in barriers]}
   if mode=='clock':
    assert len(clocks)==1, (rank,step,len(clocks))
    tick=clocks[0]
    row['clock_kernel']=compact(tick)
    next_tick=next(e for e in kernels if e['tid']==tick['tid'] and ts(e)>=end(tick))
    row['first_kernel_after_tick']=compact(next_tick)
    row['tick_end_us']=str(end(tick))
   fill=next((e for e in following if 'FillScalar' in e['name']),None)
   if fill: row['first_fill_kernel']=compact(fill)
   rows.append(row)
   retained=[scope,*barriers,*clocks,*following]
   retained.extend(e for e in kernels if e['tid']==stream and ts(scope)<=ts(e)<end(scope))
   seen=set()
   for event in retained:
    identity=(str(event.get('pid')),str(event.get('tid')),str(event['ts']),event['name'])
    if identity in seen: continue
    seen.add(identity)
    selected.append((rank,event,step))
  del obj,events,kernels,scopes
  gc.collect()
 assert sorted(ranks)==list(range(8))
 origin=min(Decimal(r['interval']['ts_us']) for r in rows)-1000
 for rank in range(8):
  pid=(mode_index+1)*100+rank
  all_events.extend([{'ph':'M','name':'process_name','pid':pid,'tid':0,'args':{'name':mode.upper()+' / rank '+str(rank)}},
                     {'ph':'M','name':'process_sort_index','pid':pid,'tid':0,'args':{'sort_index':pid}},
                     {'ph':'M','name':'thread_name','pid':pid,'tid':1,'args':{'name':'CPU alignment scopes'}}])
 streams=set()
 for rank,event,step in selected:
  pid=(mode_index+1)*100+rank
  is_scope=event['name'].startswith('alignment/')
  tid=1 if is_scope else 100+int(event['tid'])
  if (pid,tid) not in streams and not is_scope:
   all_events.append({'ph':'M','name':'thread_name','pid':pid,'tid':tid,'args':{'name':'NPU stream '+str(event['tid'])}})
   streams.add((pid,tid))
  args={'mode':mode,'rank':rank,'step':step,'time_basis':'CANN profiler; one origin per condition, no per-rank shift'}
  if not is_scope: args['Task Type']=event.get('args',{}).get('Task Type')
  all_events.append({'ph':'X','cat':'alignment' if is_scope else 'NPU kernel','name':event['name'],
                     'pid':pid,'tid':tid,'ts':float(ts(event)-origin),'dur':float(Decimal(str(event.get('dur',0)))),'args':args})
 metrics=[]
 for step in sorted({r['step'] for r in rows}):
  batch=sorted([r for r in rows if r['step']==step],key=lambda r:r['rank'])
  assert len(batch)==8
  names=sorted({r['first_model_kernel']['name'] for r in batch})
  metric={'step':step,'ranks':8,'first_model_kernel_names':names,
   'same_first_kernel_name':len(names)==1,
   'interval_entry_spread_us':spread([r['interval']['ts_us'] for r in batch]),
   'interval_return_spread_us':spread([Decimal(r['interval']['ts_us'])+Decimal(r['interval']['duration_us']) for r in batch]),
   'first_model_kernel_start_spread_us':spread([r['first_model_kernel']['ts_us'] for r in batch])}
  if all('first_fill_kernel' in r for r in batch):
   metric['first_fill_kernel_start_spread_us']=spread([r['first_fill_kernel']['ts_us'] for r in batch])
  if mode=='clock':
   metric['clock_kernel_end_spread_us']=spread([r['tick_end_us'] for r in batch])
   metric['first_kernel_after_tick_names']=sorted({r['first_kernel_after_tick']['name'] for r in batch})
   metric['first_kernel_after_tick_start_spread_us']=spread([r['first_kernel_after_tick']['ts_us'] for r in batch])
  else:
   for phase in ('start','stop'):
    spans=[next(e for e in r['barrier_scopes'] if e['name']=='alignment/barrier/'+phase) for r in batch]
    metric['barrier_'+phase+'_return_spread_us']=spread([Decimal(e['ts_us'])+Decimal(e['duration_us']) for e in spans])
  metrics.append(metric)
 extra={}
 if mode=='clock':
  traces=[json.loads(p.read_text()) for p in sorted((capture/mode/'clock').glob('clock-rank*.json'))]
  assert len(traces)==8
  extra['clock_target_agreement']=[{'step':step,'distinct_targets':len({r['target_reference_cycle'] for t in traces for r in t['records'] if r['step']==step}),
                                   'device_statuses':sorted({r['status'] for t in traces for r in t['records'] if r['step']==step})}
                                  for step in (1,2,3,4)]
 summaries.append({'mode':mode,'saved_capture_status':result['status'],'training_exit_code':result['exit_code'],
                   'trace_ranks':ranks,'origin_us':str(origin),'boundaries':metrics,**extra})
 rank_rows.extend(rows)
summary={'schema':'pangu_alignment_profile_comparison.v1','capture_date':'2026-11-29','source_commit':'da39297137e81be147aa340584c98da7bb66b9d3',
 'context':{'devices':list(range(8)),'sequence_length':32768,'layers':6,'tp':2,'cp':2,'pp':2,'vpp':2,'global_batch':4,
            'training_iterations':4,'captured_boundaries':[2,3],'period_ns':3000000000,'guard_ns':100000000},
 'measurement':'max minus min CANN profiler timestamps across eight ranks; includes profiler time conversion error',
 'display':'each condition has one common origin; ranks are never independently normalized',
 'limits':['Two captured boundaries per condition; profiling overhead is included.',
           'A following model kernel is separated from the immediate result-clone kernel after tick.',
           'No claim of physical synchronization precision or throughput improvement.'],
 'conditions':summaries}
trace={'traceEvents':all_events,'displayTimeUnit':'ms','metadata':summary}
payload=json.dumps(trace,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode()
target=destination/'barrier_vs_clock.perfetto.json'
target.write_bytes(payload)
(destination/'analysis.json').write_text(json.dumps(summary,indent=2))
(destination/'rank_boundaries.json').write_text(json.dumps(rank_rows,indent=2))
packed=base64.b64encode(zlib.compress(payload,9)).decode()
(destination/'perfetto.zlib.base64').write_text(packed)
result={'device_work_launched':False,'saved_profiles_unchanged':True,'artifact':str(target),'sha256':hashlib.sha256(payload).hexdigest(),
 'bytes':len(payload),'events':len(all_events),'encoded_bytes':len(packed),'analysis':summary,'rank_detail_path':str(destination/'rank_boundaries.json')}
if len(packed)<=42000: result['perfetto_zlib_base64']=packed
else: result['parts_required']=(len(packed)+39999)//40000
print(json.dumps(result))
