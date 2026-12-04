"""Correlate48 saved samples by identities/trace flow, without device activity or clock-domain subtraction."""
import collections,csv,json,math,pathlib,re,runpy
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-e7ce3dfa60e3-host79-v1/P04-v2-76048ce336f8');D=R/'P04-normal';state=json.loads((D/'state.json').read_text());assert state['status']=='P04_MODE_PASS'
h=runpy.run_path(str(R/'source/tests/elastic/test_ep_low_latency.py'));rows=[];schemas=[]
def norm(item):return {re.sub('[^a-z0-9]','',str(k).lower()):v for k,v in item.items()}
def number(value):
 try:return float(str(value).strip())
 except (ValueError,TypeError):return None
def span(event):
 ts=number(event.get('ts'));duration=number(event.get('dur'))
 return dict(name=event.get('name'),category=event.get('cat'),pid=event.get('pid'),tid=event.get('tid'),start=ts,end=None if ts is None or duration is None else ts+duration,duration=duration,args=event.get('args',{}))
def flow_key(event):
 return (str(event.get('cat','')),json.dumps(event.get('id',event.get('id2')),sort_keys=True))
for sample in range(3):
 for rank in range(16):
  directory=D/'output/normal'/('round_'+str(sample))/('rank_%03d'%rank);saved=json.loads((directory/'diagnostic.json').read_text());launch=saved['ranks'][rank]['launch']
  task=h['profiler_kernel_records'](directory,h['DISPATCH_PROFILER_ENTRIES']);assert len(task)==1;task=task[0];source=pathlib.Path(task['source'])
  with source.open(encoding='utf-8-sig',newline='') as stream:
   reader=csv.DictReader(stream);columns=reader.fieldnames;kernel_rows=[norm(x) for x in reader]
  candidates=[x for x in kernel_rows if str(x.get('name',x.get('opname',''))).strip()==task['name'] and number(x.get('durationus',x.get('taskdurationus')))==task['duration']]
  assert len(candidates)==1;raw=candidates[0];stream_id=raw.get('streamid');task_id=raw.get('taskid');start=task['start'];end=None if start is None else start+task['duration'];missing=[]
  row=dict(rank=rank,round=saved['round'],sample_index=sample,gate_local=launch,device_task=dict(name=task['name'],start_us=start,end_us=end,duration_us=task['duration'],stream_id=stream_id,task_id=task_id,device_id=raw.get('deviceid'),timestamp_source='kernel_details.csv'),source_csv=str(source),source_diagnostic=str(directory/'diagnostic.json'),missing=missing)

  schemas.append(dict(rank=rank,sample_index=sample,csv=str(source),columns=columns))
  previous=[]
  if stream_id is not None and start is not None:
   for item in kernel_rows:
    st=number(item.get('starttimeus',item.get('taskstarttimeus')));duration=number(item.get('durationus',item.get('taskdurationus')))
    if item.get('streamid')==stream_id and st is not None and st<start and duration is not None:previous.append((st,duration,item))
  if previous:
   st,duration,item=max(previous,key=lambda x:x[0]);row['previous_same_stream']=dict(name=item.get('name',item.get('opname')),start_us=st,end_us=st+duration,duration_us=duration,stream_id=stream_id,task_id=item.get('taskid'),gap_before_dispatch_us=start-st-duration,coverage='Recorded kernel_details rows only; not proof of complete queue history')
  else:row['previous_same_stream']=None
  traces=sorted(directory.rglob('trace_view.json'));row['trace_paths']=[str(p) for p in traces];events=[]
  for path in traces:
   if path.stat().st_size>128*1024*1024:missing.append('timeline exceeds128MiB: '+str(path));continue
   trace=json.loads(path.read_text());events.extend(trace.get('traceEvents',[]) if isinstance(trace,dict) else trace)
  if not events:missing.append('timeline events')
  task_events=[e for e in events if e.get('ph')=='X' and str(e.get('name','')).strip()==task['name'] and number(e.get('dur')) is not None and abs(number(e['dur'])-task['duration'])<.01]
  device_event=task_events[0] if len(task_events)==1 else None
  row['device_trace_event']=span(device_event) if device_event else None
  if device_event:
   trace_ids=norm(device_event.get('args',{}))
   if stream_id is None:stream_id=trace_ids.get('streamid');row['device_task']['stream_id']=stream_id
   if task_id is None:task_id=trace_ids.get('taskid');row['device_task']['task_id']=task_id
  if stream_id is None:missing.append('stream identifier in CSV and matched device trace')
  if task_id is None:missing.append('task identifier in CSV and matched device trace')
  if device_event is None:missing.append('unique dispatch device timeline span')
  apis=[e for e in events if e.get('ph')=='X' and any(k in str(e.get('name','')).lower() for k in ['aclrtlaunchkernel','rtkernellaunch'])]
  native=[e for e in events if e.get('ph')=='X' and 'dispatch_low_latency' in str(e.get('name','')).lower() and e not in task_events]
  row['native_cpu_call']=span(native[0]) if len(native)==1 else None
  if len(native)!=1:missing.append('unique native dispatch CPU span')
  matched=[];linkage=[]
  if device_event:
   dst=number(device_event.get('ts'))
   ends=[e for e in events if e.get('ph')=='f' and str(e.get('pid'))==str(device_event.get('pid')) and str(e.get('tid'))==str(device_event.get('tid')) and number(e.get('ts')) is not None and abs(number(e['ts'])-dst)<.01 and ('id' in e or 'id2' in e)]
   for ending in ends:
    for beginning in events:
     if beginning.get('ph')!='s' or flow_key(beginning)!=flow_key(ending):continue
     at=number(beginning.get('ts'))
     for api in apis:
      when=number(api.get('ts'));duration=number(api.get('dur'))
      if at is not None and when is not None and duration is not None and str(api.get('pid'))==str(beginning.get('pid')) and str(api.get('tid'))==str(beginning.get('tid')) and when-.01<=at<=when+duration+.01:
       if api not in matched:matched.append(api)
       linkage.append(dict(kind='saved Chrome flow id and containing CPU launch span',flow_id=beginning.get('id',beginning.get('id2')),flow_category=beginning.get('cat')))
   # Accept explicit stream/task equality when the API carries both identifiers.
   for api in apis:
    ids=norm(api.get('args',{}))
    if stream_id is not None and task_id is not None and str(ids.get('streamid'))==str(stream_id) and str(ids.get('taskid'))==str(task_id):
     if api not in matched:matched.append(api)
     linkage.append(dict(kind='explicit saved API stream/task identifiers'))
   if row['previous_same_stream'] is None:
    before=[e for e in events if e.get('ph')=='X' and str(e.get('pid'))==str(device_event.get('pid')) and str(e.get('tid'))==str(device_event.get('tid')) and number(e.get('ts')) is not None and number(e.get('dur')) is not None and number(e['ts'])<dst]
    if before:
     prior=max(before,key=lambda e:number(e['ts']));p=span(prior);p['gap_before_dispatch_us']=dst-p['end'];p['coverage']='Same recorded hardware trace pid/tid; not complete historical queue';row['previous_same_stream']=p
  preferred=[e for e in matched if 'aclrtlaunchkernel' in str(e.get('name','')).lower()] or matched
  row['acl_launch_cpu_call']=span(preferred[0]) if len(preferred)==1 else None;row['launch_linkage']=linkage
  row['acl_launch_candidates']=[span(e) for e in apis]
  if len(preferred)!=1:missing.append('unambiguous CPU launch to device dispatch linkage')
  if row['previous_same_stream'] is None:missing.append('preceding same-stream task and queue gap; no recorded predecessor')
  infos=[]
  for path in directory.rglob('profiler_info*.json'):
   item=json.loads(path.read_text());infos.append(dict(path=str(path),start_info=item.get('start_info'),end_info=item.get('end_info')))
  row['profiler_metadata']=infos
  if not infos:missing.append('profiler startup metadata')
  row['clock_qualification']=dict(gate_clock='per-process Python monotonic seconds; historical clock namespace not recorded',cpu_trace_clock='saved trace ts units; calibration to CSV/device not established here',device_clock='CSV task start/end within recorded profiler domain; cross-device calibration not established',cross_domain_latency_subtracted=False,cross_rank_gate_skew_computed=False)
  row['internal_stage_points']='missing: REFERENCE_PROFILE OFF; no per-core stage capture in this run'
  rows.append(row)
assert len(rows)==48
artifact=D/'sample-launch-correlation.json';artifact.write_text(json.dumps(dict(native_revision=state['revision'],runner_revision=state['runner_revision'],rows=rows,schemas=schemas,interpretation='Identity/flow association only. No CPU-minus-device latency, no global cross-device task timeline, no cross-rank gate-release skew without clock-namespace evidence. Profiler/gate timestamps do not prove device launch alignment. No long-task or JIT root-cause conclusion.'),indent=2))
flat=[]
for row in rows:
 task=row['device_task'];api=row['acl_launch_cpu_call'] or {};native=row['native_cpu_call'] or {};previous=row['previous_same_stream'] or {};gate=row['gate_local']
 flat.append(dict(rank=row['rank'],round=row['round'],sample_index=row['sample_index'],gate_enter_monotonic=gate['ready_gate_enter_monotonic'],gate_release_monotonic=gate['ready_gate_release_monotonic'],native_cpu_start=native.get('start'),native_cpu_end=native.get('end'),acl_launch_cpu_start=api.get('start'),acl_launch_cpu_end=api.get('end'),device_task_start_us=task['start_us'],device_task_end_us=task['end_us'],device_task_duration_us=task['duration_us'],stream_id=task['stream_id'],task_id=task['task_id'],previous_same_stream_task=previous.get('name'),previous_same_stream_gap_us=previous.get('gap_before_dispatch_us'),missing='; '.join(row['missing']),source_csv=row['source_csv'],trace_paths='; '.join(row['trace_paths'])))
with (D/'sample-launch-correlation.csv').open('w',newline='') as f:
 writer=csv.DictWriter(f,fieldnames=list(flat[0]));writer.writeheader();writer.writerows(flat)
missing=collections.Counter(key for row in rows for key in row['missing'])
brief=dict(status='SAVED_V2_SAMPLE_CORRELATION',samples=48,evidence_json=str(artifact),evidence_csv=str(D/'sample-launch-correlation.csv'),stream_id_samples=sum(row['device_task']['stream_id'] is not None for row in rows),task_id_samples=sum(row['device_task']['task_id'] is not None for row in rows),native_cpu_span_samples=sum(row['native_cpu_call'] is not None for row in rows),linked_cpu_launch_samples=sum(row['acl_launch_cpu_call'] is not None for row in rows),recorded_predecessor_samples=sum(row['previous_same_stream'] is not None for row in rows),missing=dict(missing),first_csv_schema=schemas[0]['columns'],first_timeline_api_names=list(dict.fromkeys(e['name'] for row in rows for e in row['acl_launch_candidates']))[:12],read_only=True,no_device_call=True,clock_domains_calibrated=False,global_timeline_or_root_cause_claim=False)
print(json.dumps(brief,separators=(',',':')))
