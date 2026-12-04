"""Summarize the existing association artifact and one saved flow schema; no device calls."""
import collections,json,pathlib,statistics
D=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-e7ce3dfa60e3-host79-v1/P04-v2-76048ce336f8/P04-normal')
item=json.loads((D/'sample-launch-correlation.json').read_text());rows=item['rows']
predecessors=collections.Counter();gaps=[];api_counts=collections.Counter();examples=[]
for row in rows:
 previous=row['previous_same_stream'];predecessors[(previous or {}).get('name','missing')]+=1
 if previous and previous.get('gap_before_dispatch_us') is not None:gaps.append(previous['gap_before_dispatch_us'])
 api_counts[len(row['acl_launch_candidates'])]+=1
 if row['rank'] in [0,15] and row['sample_index']==0:
  examples.append({k:row[k] for k in ['rank','round','gate_local','device_task','previous_same_stream','acl_launch_candidates','launch_linkage','missing']})
flow_schema=[];trace_paths=rows[0]['trace_paths']
for path in trace_paths[:1]:
 t=json.loads(pathlib.Path(path).read_text());events=t.get('traceEvents',[]) if isinstance(t,dict) else t
 for e in events:
  if e.get('ph') in ['s','f']:
   flow_schema.append({k:e[k] for k in ['name','cat','ph','ts','id','id2','pid','tid','args'] if k in e})
   if len(flow_schema)>=6:break
result=dict(status='EXISTING_CORRELATION_SUMMARIZED',samples=len(rows),predecessor_names=dict(predecessors),recorded_same_stream_gap_us=dict(samples=len(gaps),minimum=min(gaps) if gaps else None,maximum=max(gaps) if gaps else None,median=statistics.median(gaps) if gaps else None),launch_candidate_count_histogram=dict(api_counts),examples=examples,first_trace_flow_examples=flow_schema,clock_namespace='not recorded for historical workers; no cross-rank gate-release comparison',interpretation='Previous events and gaps are within the saved device stream trace only, not a CPU-to-device latency or complete queue history. Candidate CPU launch association is unresolved; do not equate failed matching with absence of every possible relation. No unique long-kernel cause established.',no_device_call=True)
(D/'sample-launch-correlation-summary.json').write_text(json.dumps(result,indent=2))
# Return bounded evidence; detailed examples remain in the local artifact.
brief={k:v for k,v in result.items() if k!='examples'};brief['example']=examples[:1];text=json.dumps(brief,separators=(',',':'))
if len(text.encode())>6500:brief.pop('example',None);text=json.dumps(brief,separators=(',',':'))
print(text)
