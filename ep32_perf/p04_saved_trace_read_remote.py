"""Read completed normal trace evidence only; never launch/profile/synchronize devices."""
import csv,datetime,hashlib,json,pathlib,re,runpy
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-e7ce3dfa60e3-host79-v1');D=R/'P04-normal';s=json.loads((D/'state.json').read_text());assert s['status']=='P04_MODE_PASS'
h=runpy.run_path(str(R/'source/tests/elastic/test_ep_low_latency.py'));output=D/'output'/'normal';rows=[];metadata=[];csv_inventory=[]
for iteration in range(3):
 for rank in range(16):
  directory=output/('round_'+str(iteration))/('rank_%03d'%rank)
  records=h['profiler_kernel_records'](directory,h['DISPATCH_PROFILER_ENTRIES']);assert len(records)==1
  record=records[0];start=record['start'];row=dict(round=iteration,rank=rank,task_name=record['name'],task_start_us=start,task_end_us=None if start is None else start+record['duration'],task_duration_us=record['duration'],source_csv=record['source']);rows.append(row)
  path=pathlib.Path(record['source']);csv_inventory.append(dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),columns=next(csv.reader(path.open(encoding='utf-8-sig')))))
  for path in directory.rglob('profiler_info*.json'):
   if path.stat().st_size>1024*1024:continue
   item=json.loads(path.read_text());metadata.append(dict(round=iteration,rank=rank,path=str(path),top_level_fields=list(item),start_info=item.get('start_info'),end_info=item.get('end_info')))
selected=[]
for iteration in range(3):
 rr=[x for x in rows if x['round']==iteration]
 for row in [min(rr,key=lambda x:x['task_duration_us']),max(rr,key=lambda x:x['task_duration_us'])]:
  directory=output/('round_'+str(iteration))/('rank_%03d'%row['rank'])
  for path in directory.rglob('trace_view.json'):
   if path.stat().st_size>32*1024*1024:
    selected.append(dict(round=iteration,rank=row['rank'],path=str(path),skipped='trace exceeds32MiB'));continue
   trace=json.loads(path.read_text());events=trace.get('traceEvents',[]) if isinstance(trace,dict) else trace
   evidence=[]
   for event in events:
    name=str(event.get('name',''))
    if any(word in name.lower() for word in ['profilerstep','pytorch profiler','dispatch_low_latency','dispatch_server_dedup_kernel','aclrtlaunchkernel','rtkernellaunch']):
     evidence.append({k:event[k] for k in ['name','cat','ph','ts','dur','pid','tid'] if k in event})
   selected.append(dict(round=iteration,rank=row['rank'],path=str(path),matching_events=evidence))
result=dict(revision=s['revision'],mode='normal',task_records=rows,profiler_info=metadata,csv_inventory=csv_inventory,selected_timeline_evidence=selected,coverage='All48 task records; available profiler_info metadata; timelines only fastest/slowest task rank in each round',limits='Raw saved host/device trace timestamps only. ProfilerStep is a recorded span, not proof of profiler-enter readiness. No post-profiler common gate or warmup in this fixed runner. Clock-domain equivalence and cause of long tasks are not established. No device call/replay.',read_only=True,no_device_call=True)
artifact=D/'saved-trace-evidence.json';artifact.write_text(json.dumps(result,indent=2))
preready=R/'P04-pre-ready/state.json';pr=json.loads(preready.read_text()) if preready.exists() else {}
brief=dict(status='SAVED_TRACE_EVIDENCE_READ',task_records=len(rows),profiler_info_files=len(metadata),selected_timeline_files=len(selected),evidence=str(artifact),pre_ready_state={k:pr[k] for k in ['status','exit','post_idle','correctness','started_UTC'] if k in pr},rounds=[dict(round=i,minimum=min(x['task_duration_us'] for x in rows if x['round']==i),maximum=max(x['task_duration_us'] for x in rows if x['round']==i)) for i in range(3)],missing=[] if metadata else ['explicit profiler startup metadata'],limitations=result['limits'])
print(json.dumps(brief,separators=(',',':')))
