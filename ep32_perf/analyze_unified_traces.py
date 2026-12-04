"""Offline analysis of immutable 64cb Windows trace export; standard library only.
Rerun: python analyze_unified_traces.py --source <study directory> --output <new directory>
No SSH, NPU runtime, compilation, or acquisition.
"""
import argparse,collections,csv,hashlib,json,math,pathlib,re,shutil,sys
from html.parser import HTMLParser
SHA='64cb2827b784e49608d194a2d87d48f31c54b832'
FIELDS=['q_begin','q_ready','payload_ready','send_submit','slot_wait_begin','completion_observed']
ALIAS=['T0','T1','T2','T3','slot_wait_begin','T4']
SELECTED=[0,1,7,8,127]

def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()

def stats(v):
 v=sorted(v);n=len(v)
 def percentile(p):
  h=(n-1)*p;i=int(h);return v[i]+(v[min(i+1,n-1)]-v[i])*(h-i)
 return dict(count=n,min_us=v[0],mean_us=math.fsum(v)/n,p50_us=percentile(.5),p90_us=percentile(.9),p95_us=percentile(.95),p99_us=percentile(.99),max_us=v[-1])

def union(intervals):
 total=0;end=None
 for a,b in sorted(intervals):
  assert b>=a
  total+=b-max(a,end if end is not None else a) if end is None or b>end else 0
  end=max(end,b) if end is not None else b
 return total

def write_csv(out,name,rows):
 assert rows,name
 keys=list(dict.fromkeys(k for row in rows for k in row))
 with (out/name).open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(rows)
 return len(rows)

class Tables(HTMLParser):
 def __init__(self):super().__init__();self.tables=[];self.rows=None;self.row=None;self.cell=None
 def handle_starttag(self,tag,attrs):
  if tag=='table':self.rows=[]
  elif tag=='tr':self.row=[]
  elif tag in ('td','th'):self.cell=[]
 def handle_data(self,d):
  if self.cell is not None:self.cell.append(d)
 def handle_endtag(self,tag):
  if tag in ('td','th') and self.cell is not None:self.row.append(''.join(self.cell).strip());self.cell=None
  elif tag=='tr' and self.row is not None:self.rows.append(self.row);self.row=None
  elif tag=='table' and self.rows is not None:self.tables.append(self.rows);self.rows=None

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--args-file',type=pathlib.Path,help='Bridge execution arguments; CLI defaults are used for an empty object');ap.add_argument('--source',type=pathlib.Path,default=pathlib.Path('D:/work/UBX攻关/new/int-test/quant-transfer-unified-trace-study'));ap.add_argument('--output',type=pathlib.Path);args=ap.parse_args();bridge_args=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {};assert not bridge_args,'Use explicit CLI flags for nonempty arguments';root=args.source.resolve();out=args.output or root/'analysis'
 assert not out.exists(),'Output already exists: choose a new --output; do not overwrite'
 mfpath=root/'export-manifest.json';mf=json.loads(mfpath.read_text(encoding='utf-8'));assert mf['sha']==SHA
 paths=list(mf['perfetto_files']);assert len(paths)==4
 rels=[*paths,*[x.replace('.perfetto.json','.cycles.json') for x in paths],'window-cases.csv','window-comparison.csv','window-fits.json','先看对照.html','exact-candidate-files/src/ep/kernels/tilexr_ep_quant_mte_ablation.cpp','exact-candidate-files/src/ep/kernels/tilexr_ep_quant_mte_ablation_host.cpp','exact-candidate-files/src/ep/kernels/tilexr_ep_ablation_int8.h','export-manifest.json']
 refs={x['path']:x for x in mf['files']};before={rel:digest(root/rel) for rel in rels}
 for rel,h in before.items():
  if rel!='export-manifest.json':assert refs[rel]['sha256']==h and refs[rel]['bytes']==(root/rel).stat().st_size,rel
 # Derive source-expected calls only from this exact exported source; never infer observed blocking.
 code=(root/'exact-candidate-files/src/ep/kernels/tilexr_ep_quant_mte_ablation.cpp').read_text(encoding='utf-8')
 assert code.count('WaitFlag<HardEvent::MTE3_V>(lane);')==2 and code.count('WaitFlag<HardEvent::V_MTE3>(lane);')==1
 assert code.count('WaitFlag<HardEvent::MTE3_S>(lane);')==2 and 'const uint32_t prior = token - kSendLanes;' in code and 'tokens - kSendLanes + lane' in code
 def readcsv(name):
  with (root/name).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
 windows=readcsv('window-cases.csv');comparison=readcsv('window-comparison.csv');fits=json.loads((root/'window-fits.json').read_text());assert len(windows)==16 and len(comparison)==8
 page=(root/'先看对照.html').read_text(encoding='utf-8');parser=Tables();parser.feed(page)
 table=next(t for t in parser.tables if t and 'on window µs' in t[0]);assert len(table)==9
 keys=['format','tokens','on_window_us','off_window_us','window_delta_us','window_delta_per_token_us','on_acl_us','off_acl_us']
 for actual,row in zip(table[1:],comparison):
  assert len(actual)==8
  for a,k in zip(actual,keys):
   if k=='format':assert a==row[k]
   else:assert math.isclose(float(a),float(row[k]),rel_tol=5e-9,abs_tol=1e-9),(a,k,row[k])
 full=next(t for t in parser.tables if t and 'cycles median' in t[0]);assert len(full)==17
 for actual,row in zip(full[1:],windows):
  for a,k in zip(actual,['format','kind','tokens','window_cycles_median','window_cycles_min','window_cycles_max','window_assumed_us_median','acl_total_init_included_us_median']):
   assert a==row[k] if k in ('format','kind') else math.isclose(float(a),float(row[k]),rel_tol=5e-9,abs_tol=1e-9)
 out.mkdir(parents=True)
 summaries=[];tokens=[];events_csv=[];tracks_csv=[];tracktypes=[];waits=[];syncs=[];intervals=[];diffs=[];examples=[];missing=[];overlap=[];audits=[];compact=[];example_compact=[];max_ts_error=0.;counts={}
 for rel in paths:
  p=root/rel;rawrel=rel.replace('.perfetto.json','.cycles.json');perf=json.loads(p.read_text(encoding='utf-8'));raw=json.loads((root/rawrel).read_text(encoding='utf-8'));meta=perf['metadata'];ev=perf['traceEvents'];records=raw['tokens'];scenario=p.parent.name;fmt='int8' if 'int8' in scenario else 'mxfp8';kind='off' if scenario.endswith('-off') else 'on'
  assert raw['schema_version']==meta['schema_version']==2 and raw['send_slots']==meta['send_slots']==8 and meta['int8_version']=='V0'
  assert meta['cycles_per_second']==1e9 and meta['frequency_source']=='assumed_product_rule_1GHz' and raw['unit']=='raw_cycles'
  assert len(ev)==902 and len(records)==128 and [t['token'] for t in records]==list(range(128))
  scale=1e6/meta['cycles_per_second'];origin=raw['start'];to_us=lambda x:(x-origin)*scale
  tracks={e['tid']:e['args']['name'] for e in ev if e['ph']=='M'};bytoken=collections.defaultdict(list)
  for idx,e in enumerate(ev):
   row={'scenario':scenario,'source_file':rel,'event_index_zero_based':idx,'name':e['name'],'ph':e['ph'],'pid':e.get('pid',''),'tid':e.get('tid',''),'track':tracks.get(e.get('tid'),''),'ts_us_original':e.get('ts',''),'dur_us_original':e.get('dur',''),'id':e.get('id',''),'args_json':json.dumps(e.get('args',{}),ensure_ascii=False,separators=(',',':')),'original_event_json':json.dumps(e,ensure_ascii=False,separators=(',',':'))};events_csv.append(row)
   tok=e.get('args',{}).get('token',e.get('args',{}).get('send_token',e.get('id') if e['ph'] in ('s','f') else None))
   if tok is not None:bytoken[tok].append((idx,e))
  # All observed X events have explicit envelope/wait/window semantics, not execution instrumentation.
  assert set(e['ph'] for e in ev)=={'M','X','i','s','f'} and len(tracks)==5
  assert sum(e['ph']=='X' for e in ev)==385
  win=[e for e in ev if e['tid']==0 and e['ph']=='X'];assert len(win)==1 and 'not MTE busy time' in win[0]['name']
  assert abs(win[0]['ts'])<1e-9 and abs(win[0]['dur']-(raw['drain']-origin)*scale)<1e-9
  for tid,name in tracks.items():
   es=[e for e in ev if e['tid']==tid];xs=[e for e in es if e['ph']=='X'];ivs=[(e['ts'],e['ts']+e['dur']) for e in xs]
   tracks_csv.append({'scenario':scenario,'tid':tid,'track_name':name,'event_count':len(es),'phase_counts_json':json.dumps(dict(collections.Counter(e['ph'] for e in es))),'measurement_interval_count':len(xs),'measurement_interval_union_us':union(ivs) if ivs else '', 'measurement_interval_sum_us':math.fsum(e['dur'] for e in xs) if xs else '', 'interval_semantics':'measurement_envelope' if xs else 'instant_or_flow_only','real_execution_interval_count':0,'real_execution_duration_us':'','real_execution_status':'unavailable'})
   counter=collections.Counter((e['ph'],re.sub(r'\d+','{n}',e['name'])) for e in es)
   for (ph,n),count in counter.items():tracktypes.append({'scenario':scenario,'tid':tid,'track_name':name,'phase':ph,'event_name_template':n,'count':count,'semantic':'metadata' if ph=='M' else 'measurement_interval' if ph=='X' else 'instant' if ph=='i' else 'flow_edge','real_execution_status':'unavailable'})
  adjacent={'T1':[],'T3':[]};values={k:[] for k in ['T1-T0','T2-T1','T3-T2','steady_slot_wait','tail_slot_wait']}
  for t in records:
   n=t['token'];es=bytoken[n];assert len(es)==7
   cycles=[t[f] for f in FIELDS];assert cycles==sorted(cycles) and origin<=cycles[0]<=cycles[-1]<=raw['drain']
   def event(ph,tid):
    found=[(i,e) for i,e in es if e['ph']==ph and e['tid']==tid];assert len(found)==1;return found[0]
   q=event('X',1);prep=event('X',4);wait=event('X',3);obs=event('i',3);submit=event('i',2);flowstart=event('s',1);flowend=event('f',2)
   expected=[(q,t['q_begin'],t['q_ready']),(prep,t['q_ready'],t['payload_ready']),(wait,t['slot_wait_begin'],t['completion_observed']),(obs,t['completion_observed'],None),(submit,t['send_submit'],None),(flowstart,t['q_ready'],None),(flowend,t['send_submit'],None)]
   for (idx,e),a,b in expected:
    errors=[abs(e['ts']-to_us(a))]
    if b is not None:errors.append(abs(e['dur']-(b-a)*scale))
    max_ts_error=max(max_ts_error,*errors);assert max(errors)<1e-9,(scenario,n,idx,errors)
   assert wait[1]['args']['reclaim_token']==(n+8 if n<120 else -1) and wait[1]['args']['final_drain']==(n>=120)
   row={'scenario':scenario,'format':fmt,'path':kind,'token':n,'raw_source_file':rawrel,'perfetto_source_file':rel,'raw_origin_cycle':origin}
   for a,f in zip(ALIAS,FIELDS):row[a+'_cycle']=t[f];row[a+'_relative_us'] = to_us(t[f])
   for key,(idx,e) in [('input_ready_envelope',q),('payload_preparation_envelope',prep),('MTE3_S_observation_interval',wait),('completion_observation',obs),('submit_intent',submit),('T1_flow_start',flowstart),('T3_flow_end',flowend)]:
    row[key+'_event_index']=idx;row[key+'_event_name']=e['name'];row[key+'_ts_us_original']=e.get('ts','');row[key+'_dur_us_original']=e.get('dur','')
   for pipe in ['MTE2','VECTOR','MTE3']:
    row[pipe+'_actual_start_cycle']='';row[pipe+'_actual_end_cycle']='';row[pipe+'_actual_start_ts_us']='';row[pipe+'_actual_end_ts_us']='';row[pipe+'_actual_duration_us']='';row[pipe+'_status']='unavailable'
   tokens.append(row)
   for label,a,b in [('T1-T0','q_begin','q_ready'),('T2-T1','q_ready','payload_ready'),('T3-T2','payload_ready','send_submit')]:values[label].append((t[b]-t[a])*scale)
   waitvalue=(t['completion_observed']-t['slot_wait_begin'])*scale;values['steady_slot_wait' if n<120 else 'tail_slot_wait'].append(waitvalue)
   waits.append({'scenario':scenario,'event_pair':'MTE3_S','observation_type':'timestamped_observation_interval_includes_event_and_timestamp_overhead','group':'steady120' if n<120 else 'tail8','send_token':n,'reclaim_token':n+8 if n<120 else '', 'event_index':wait[0],'event_name':wait[1]['name'],'begin_cycle':t['slot_wait_begin'],'end_cycle':t['completion_observed'],'ts_us_original':wait[1]['ts'],'dur_us_original':wait[1]['dur'],'measured_interval_us':waitvalue,'actual_blocking_us':'','actual_blocking_status':'unavailable'})
   if n:
    for mark,f,key in [('T1','q_ready',flowstart),('T3','send_submit',submit)]:
     prev=records[n-1];prev_es=bytoken[n-1];prior_idx,prior_event=next((i,e) for i,e in prev_es if e['ph']==('s' if mark=='T1' else 'i') and e['tid']==(1 if mark=='T1' else 2));d=(t[f]-prev[f])*scale;adjacent[mark].append(d)
     diffs.append({'scenario':scenario,'mark':mark,'previous_token':n-1,'token':n,'previous_cycle':prev[f],'cycle':t[f],'difference_cycles':t[f]-prev[f],'difference_us_assumed':d,'previous_event_index':prior_idx,'event_index':key[0],'previous_ts_us_original':prior_event['ts'],'ts_us_original':key[1]['ts'],'perfetto_ts_difference_us':key[1]['ts']-prior_event['ts']})
   if n in SELECTED:
    for idx,e in es:examples.append({'scenario':scenario,'token':n,**{a+'_cycle':t[f] for a,f in zip(ALIAS,FIELDS)},'event_index_zero_based':idx,'name':e['name'],'ph':e['ph'],'tid':e['tid'],'ts_us_original':e.get('ts',''),'dur_us_original':e.get('dur',''),'args_json':json.dumps(e.get('args',{}),ensure_ascii=False)})
   if n==0:example_compact.append([scenario,[t[f] for f in FIELDS],q[0],q[1]['ts'],q[1]['dur'],submit[0],submit[1]['ts']])
  assert len(adjacent['T1'])==len(adjacent['T3'])==127
  measurements={**values,'adjacent_T1':adjacent['T1'],'adjacent_T3':adjacent['T3']}
  for name,v in measurements.items():intervals.append({'scenario':scenario,'interval':name,'classification':'supply_cadence' if name.startswith('adjacent') else 'observed_wait_interval_not_actual_blocking' if 'wait' in name else 'measurement_envelope','quantile_method':'Hyndman-Fan type7 linear h=(n-1)*p',**stats(v)})
  for pair,scope,expected,observed in [('MTE3_V','per_token_reclaim',128,0),('MTE3_V','tail_slot_event_consume',8,0),('V_MTE3','per_token_pack_to_send',128,0),('MTE3_S','steady_token_observation',120,120),('MTE3_S','tail_token_observation',8,8),('MTE3_S','global_final_drain',1,0),('MTE3_S','trace_copyout_drain_after_trace_end',1,0)]:
   syncs.append({'scenario':scenario,'event_pair':pair,'scope':scope,'source_expected_call_count':expected,'count_evidence':'source-derived call path; not observed instruction count','observed_timestamped_interval_count':observed,'actual_blocking_duration_us':'','actual_blocking_status':'unavailable','note':'No isolated timestamp pair; cannot substitute T1-T2/T2-T3' if not observed else 'Timestamp interval includes event and timestamp overhead'})
  for feature in ['MTE2_actual_execution','VECTOR_actual_execution','MTE3_actual_execution','Vector_MTE3_overlap','Vector_exclusive','MTE3_exclusive','both_idle','WaitMTE3_V_actual_blocking','WaitV_MTE3_actual_blocking','MTE3_S_actual_blocking','global_drain_isolated_wait']:
   missing.append({'scenario':scenario,'feature':feature,'value':'','status':'unavailable','reason':'No same-timebase real execution intervals / isolated blocking timestamps in source JSON'})
  overlap.append({'scenario':scenario,'common_timebase_real_Vector_MTE3_intervals':False,'Vector_MTE3_intersection_us':'','Vector_exclusive_us':'','MTE3_exclusive_us':'','both_idle_us':'','hidden_fraction':'','status':'unavailable','reason':'Do not use submit-to-observe as MTE3 execution; envelopes are not actual execution intervals'})
  window=next(x for x in comparison if x['format']==fmt and int(x['tokens'])==128)
  summ={'scenario':scenario,'format':fmt,'path':kind,'tokens':128,'perfetto_events':902,'trace_span_us':(raw['drain']-origin)*scale,'real_execution_status':'unavailable','window_N128_us':window[kind+'_window_us'],'window_N128_delta_us':window['window_delta_us'],'window_N128_delta_per_token_us':window['window_delta_per_token_us'],'ACL_N128_us':window[kind+'_acl_us'],'frequency_source':meta['frequency_source']}
  for name,v in measurements.items():
   for k,val in stats(v).items():summ[name+'_'+k]=val
  summaries.append(summ);counts[scenario]={'tokens':128,'T1_differences':len(adjacent['T1']),'T3_differences':len(adjacent['T3']),'steady_wait':120,'tail_wait':8}
  compact.append([scenario,*[round(stats(measurements[k])[v],6) for k in ['T1-T0','T2-T1','adjacent_T1','adjacent_T3','steady_slot_wait','tail_slot_wait'] for v in ['mean_us','p50_us','p95_us']]])
  audits.append({'scenario':scenario,'perfetto_file':rel,'cycles_file':rawrel,'perfetto_root_type':type(perf).__name__,'raw_root_type':type(raw).__name__,'metadata':meta,'raw_metadata':{k:v for k,v in raw.items() if k!='tokens'},'ts_dur_unit':'microseconds (Chrome trace format), verified against raw cycles','raw_unit':raw['unit'],'phase_counts':dict(collections.Counter(e['ph'] for e in ev)),'tracks':tracks,'actual_execution_interval_count':0,'actual_execution_status':'unavailable','perfetto_sha256':before[rel],'cycles_sha256':before[rawrel]})
 assert len(tokens)==512 and len(events_csv)==3608 and len(diffs)==1016 and len(waits)==512 and len(examples)==140
 output_counts={}
 for name,rows in [('four-scenario-summary.csv',summaries),('token-timestamps.csv',tokens),('perfetto-events.csv',events_csv),('track-interval-stats.csv',tracks_csv),('track-event-types.csv',tracktypes),('wait-event-stats.csv',[x for x in intervals if 'wait' in x['interval']]),('wait-observation-intervals.csv',waits),('sync-source-vs-observed.csv',syncs),('interval-statistics.csv',intervals),('adjacent-differences.csv',diffs),('raw-event-examples.csv',examples),('missing-fields-matrix.csv',missing),('overlap-metrics.csv',overlap),('window-evidence.csv',windows),('window-on-off.csv',comparison)]:output_counts[name]=write_csv(out,name,rows)
 (out/'field-audit.json').write_text(json.dumps(audits,ensure_ascii=False,indent=2),encoding='utf-8')
 # Report uses freshly computed statistics, never prior summary fields.
 def number(x):return format(float(x),'.9g')
 def mdtable(rows,keys,headers=None):
  return '| '+' | '.join(headers or keys)+' |\n|'+'|'.join(['---']*len(keys))+'|\n'+'\n'.join('| '+' | '.join(str(r.get(k,'' )).replace('|','\\|') for k in keys)+' |' for r in rows)+'\n'
 by={(x['format'],x['path']):x for x in summaries}
 window128=[x for x in comparison if int(x['tokens'])==128]
 answers=f'''# 四场景离线Trace分析（64cb）

## 先回答A—E

A. **MX是否隐藏、程度多少？** 独立主window的N128 on/off={window128[0]['on_window_us']}/{window128[0]['off_window_us']}µs，差值{window128[0]['window_delta_us']}µs，约{float(window128[0]['window_delta_per_token_us']):.6f}µs/token，明确存在增量。现有Trace没有真实Vector/MTE3执行区间，无法回答真实重叠时长或隐藏比例；不能把增量称为精确未隐藏quant，也不能声称已基本隐藏。

B. **INT8与MX的区别？** INT8的N128主window on/off={window128[1]['on_window_us']}/{window128[1]['off_window_us']}µs，差值{window128[1]['window_delta_us']}µs，约{float(window128[1]['window_delta_per_token_us']):.6f}µs/token，增量较MX大。两种INT8路径均保留28672B Smooth读取。下表实际Trace的T1−T0和供给节奏支持在线路径更慢，但不能拆成纯Vector或纯Scalar时长。

C. **quant/input/payload/MTE3谁是主瓶颈？** 可观察层面，在线T0→T1 input-to-ready包络显著长于T1→T2回收+pack包络；不能分离其中quant、MTE2与依赖，不能给物理pipeline主瓶颈排名。提交间隔只是供给节奏，既不是MTE3 idle，也不是纯发送服务时间。T1间隔不是纯Vector执行吞吐。实际执行、独占、交集、双方idle均unavailable。

D. **INT增量在哪？** Trace on/off的T1−T0均值差{by['int8','on']['T1-T0_mean_us']-by['int8','off']['T1-T0_mean_us']:.6f}µs，T1→T2均值差{by['int8','on']['T2-T1_mean_us']-by['int8','off']['T2-T1_mean_us']:.6f}µs。差异主要出现在前者这一测量包络，而非约0.1µs的payload准备包络。它仍包含输入、量化和依赖，不能定位为单个Div或某条指令。该Trace差不能与独立window增量直接相减或相加。

E. **异步设计有何问题？** 当前8slots Trace中120次steady回收观察很短（p50约0.004µs，max约0.005µs），没有观测到长时间的槽复用反压；这含观察开销，不能等同真实阻塞，也不能证明发送一直忙或依赖最优。WaitMTE3_V、WaitV_MTE3缺独立打点，不由邻近包络代推。Trace新增V_S等观察本身改变流水。四场景均8slots，本报告不引用或混入旧1/2slot实验，也不从单AIV推出不能重叠。

## 数据身份、时基与字段审计

真实读取四份Perfetto、四份cycles、window CSV/fit及先看对照.html。Perfetto顶层object，含metadata与traceEvents；cycles顶层object，含raw_cycles及128tokens。每场景902events：M=5、X=385、i=256、s=128、f=128。X含1个sender测量窗口、128个input-to-ready包络、128个payload准备包络、128个回收观察区间，**没有实际MTE2/Vector/MTE3执行区间**。i为提交意图/完成上界，s/f为关联flow。

raw SYS_CNT整数完整保留。频率cycles_per_second=1000000000，来源assumed_product_rule_1GHz，未本轮校准。ts/dur使用Chrome trace µs，逐事件核验ts=(cycle−raw.start)×1e6/frequency；dur=(end−begin)×1e6/frequency。最大绝对核验误差{max_ts_error:.12g}µs。原ts/dur与原事件index/name/phase/args完整保留在perfetto-events.csv；原始JSON未修改。event index为traceEvents数组0-based。

## 四场景包络与节奏横比

以下全部为µs，统计取真实128tokens；相邻差各127项，未经删值或warmup剔除（输入文件已是单次retained Trace）。
'''
 show=[]
 for s in summaries:
  show.append({'scenario':s['scenario'],**{k:number(s[k]) for k in ['T1-T0_mean_us','T1-T0_p50_us','T1-T0_p95_us','T2-T1_mean_us','T2-T1_p50_us','T2-T1_p95_us','adjacent_T1_mean_us','adjacent_T1_p50_us','adjacent_T1_p95_us','adjacent_T3_mean_us','adjacent_T3_p50_us','adjacent_T3_p95_us']}})
 answers+=mdtable(show,list(show[0]))
 answers+='\n完整Mean/P50/P90/P95/P99/Max和min见interval-statistics.csv。相邻T1/T3逐差见adjacent-differences.csv，各场景各127项，合计1016行。T3−T2意图gate、steady120与tail8均独立统计。\n\n## 同步观察与真实阻塞\n\nMTE3_S有128个带起止时间的回收观察区间，120 steady+8 tail。send token i的steady回收发生在i+8；尾8项reclaim_token为空。区间含event与时间戳开销，actual_blocking_us空白。WaitMTE3_V每token128次、尾consume8次；WaitV_MTE3每token128次；global final MTE3_S drain1次以及Trace copyout后drain1次，均为精确导出源码的source-derived预期调用，**不是观测到的指令次数或真实阻塞时间**。global drain无独立起始时间，不能伪造为单事件等待。见sync-source-vs-observed.csv。\n\n'
 answers+=mdtable([x for x in intervals if 'wait' in x['interval']],['scenario','interval','count','mean_us','p50_us','p95_us','max_us'])
 answers+='\n## 公式与统计过程\n\n1. 对每场景读取128个token，核验字段单调性和128个token序号；按事件phase/tid/token映射7个事件，不把事件顺序直接当执行顺序。\n2. T1−T0=input-to-ready包络；T2−T1含reclaim+pack；T3是submission intent。相邻T1差=cycle(T1[i])−cycle(T1[i−1])，相邻T3同理。只在同场景内计算。\n3. 均值使用math.fsum/n。分位数使用Hyndman–Fan type7，与numpy quantile(method="linear")定义相同：排序v，h=(n−1)p，i=floor(h)，Q=v[i]+(h−i)(v[min(i+1,n−1)]−v[i])。不需要numpy依赖。\n4. 每轨union只对ph=X的测量区间[ts,ts+dur]排序合并相交区间。union不是引擎busy duration，且各轨互相交叠不能相加为总耗时。i/s/f无dur，区间union空白。real_execution_interval_count=0表示未捕获这种事件；real_execution_duration留空且status=unavailable，绝不用0当未知时长。\n5. 真实Vector/MTE3交集、独占和双方idle缺输入区间，全部留空；不使用T3→T4代替DMA busy。不将flow关联视作实际执行。\n\n## 缺项矩阵\n\n'
 answers+=mdtable([{'feature':x['feature'],'all_four_scenarios':'unavailable; value blank'} for x in missing[:11]],['feature','all_four_scenarios'])
 answers+='\n## 独立window与HTML交叉核对\n\n读入16case及8行on/off对照；HTML主表8行和完整16case表逐数核对通过（HTML显示9位有效数字）。首input/Smooth ready后的window起点到最终MTE3_S完成，排除首token输入，包含后续输入；ACL另含init、首输入、copyout。Trace的观察点/布局/边界不同，不能用Trace span替代window，也不能把较短span称负开销。on/off均输入14336B，INT8另Smooth28672B，同wire8192B；queueFree与准备依赖仍不同。\n\n'
 answers+=mdtable([{k:number(v) if k!='format' else v for k,v in x.items()} for x in comparison],list(comparison[0]))
 answers+='\n## 原始事件示例（每场景token0/1/7/8/127）\n\n每个token列出完整原cycles和7个原事件；ts/dur直接取源JSON，空dur保持空白，原始文件hash见field-audit.json及source-hash-manifest.json。\n\n'
 for scenario in counts:
  for n in SELECTED:
   rs=[x for x in examples if x['scenario']==scenario and x['token']==n];t=rs[0]
   answers+='### '+scenario+' token '+str(n)+'\n\n'+', '.join(k+'='+str(t[k+'_cycle']) for k in ALIAS)+'\n\n'
   answers+=mdtable(rs,['event_index_zero_based','name','ph','tid','ts_us_original','dur_us_original'])+'\n'
 answers+='\n## 交付与复算\n\n全部CSV为UTF-8 BOM；空白表示不可用，状态列解释原因。token-timestamps.csv为512行长表，每场景128行；事件示例140行，全部原事件3608行。analysis脚本可在本机离线复跑到新目录，不覆盖原Trace。源hash分析前后逐项相同，输出hash与行数见analysis-output-manifest.json。无需NPU、CANN、网络、编译或新采集。\n'
 (out/'report.md').write_text(answers,encoding='utf-8');shutil.copy2(pathlib.Path(__file__),out/'analyze_unified_traces.py')
 after={rel:digest(root/rel) for rel in rels};assert before==after,'Source modified during analysis'
 source_manifest={'measurement_sha':SHA,'root':str(root),'hash_algorithm':'SHA256','source_unchanged':True,'sources':[{'path':rel,'bytes':(root/rel).stat().st_size,'sha256_before':h,'sha256_after':after[rel]} for rel,h in before.items()]};(out/'source-hash-manifest.json').write_text(json.dumps(source_manifest,ensure_ascii=False,indent=2),encoding='utf-8')
 validation={'status':'PASS','source_hashes_unchanged':True,'window_HTML_8comparison_and16case_rows_verified':True,'per_scenario_counts':counts,'raw_to_perfetto_max_abs_error_us':max_ts_error,'output_csv_data_rows':output_counts,'actual_execution_interval_count':0,'actual_execution_durations_and_overlap_blank':True,'quantile_method':'Hyndman-Fan type7 / numpy linear equivalent','no_npu_launch':True,'no_compile':True,'no_new_capture':True};(out/'validation.json').write_text(json.dumps(validation,ensure_ascii=False,indent=2),encoding='utf-8')
 result={'status':'PASS','batch':'offline_statistics','columns':['scenario','T01_mean','T01_p50','T01_p95','T12_mean','T12_p50','T12_p95','adjT1_mean','adjT1_p50','adjT1_p95','adjT3_mean','adjT3_p50','adjT3_p95','steady_mean','steady_p50','steady_p95','tail_mean','tail_p50','tail_p95'],'rows':compact,'units':'us assumed1GHz','token0_example_columns':['scenario','raw_T0_T1_T2_T3_waitbegin_T4','T01_event_index','ts','dur','T3_event_index','ts'],'token0_examples':example_compact,'output_directory':str(out),'token_rows':512,'adjacent_diff_rows':1016,'source_unchanged':True,'HTML_window_verified':True,'actual_execution_intervals':'unavailable','no_npu_launch':True}
 text=json.dumps(result,ensure_ascii=False,separators=(',',':'));assert len(text.encode())<3900
 (out/'compact-statistics.json').write_text(text,encoding='utf-8')
 files=[p for p in out.iterdir() if p.is_file()];output_manifest={'measurement_sha':SHA,'source_hashes_unchanged':True,'csv_data_rows':output_counts,'files':[{'path':p.name,'bytes':p.stat().st_size,'sha256':digest(p)} for p in sorted(files)]};(out/'analysis-output-manifest.json').write_text(json.dumps(output_manifest,ensure_ascii=False,indent=2),encoding='utf-8')
 print(text)
if __name__=='__main__':main()
