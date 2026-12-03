import ast,bisect,collections,hashlib,json,sqlite3,time
from pathlib import Path
root=Path('/home/ma-user/.cache/glm52-prefill-f0e03742');run=root/'prefill50-20261202-1/baseline-20261203-3';profile=next((run/'fast-export-1').glob('PROF_*'));work=run/'intermediate-comm-rank0-1'
r=json.loads((run/'launch-receipt.json').read_text());assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest()==r['boot_sha256']
state=json.loads((work/'status.json').read_text());offset=state['time_offset_ns'];windows=json.loads((run/'validated-request-windows-1.json').read_text())['node0'];starts=[x['start_ns']-offset for x in windows];ends=[x['end_ns']-offset for x in windows]
def open_read(path):
 c=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2);c.execute('PRAGMA query_only=ON');deadline=time.monotonic()+50;c.set_progress_handler(lambda:int(time.monotonic()>deadline),100000);return c
out={'read_only':True,'kernel_launch':False,'rank':0,'analysis_complete':False,'observed_unix':time.time(),'lifecycle_scope':'Full-request master intervals linked to independently verified prefill operations; overlap with decode marker audited separately'}
ops={};owners=collections.defaultdict(set);parse_errors=[];ids_for_op={}
with open_read(profile/'host/sqlite/hccl.db') as c:
 for connection,ids,op,dtype,count in c.execute('SELECT connection_id,kfc_connection_ids,op_type,data_type,count FROM HCCLOP'):
  ops[connection]=(op,dtype,count)
  if ids is None or ids in ('','None','N/A'):continue
  try:
   values=ast.literal_eval(ids) if isinstance(ids,str) else ids
   if isinstance(values,int):values=[values]
   assert isinstance(values,(list,tuple,set)) and all(isinstance(x,int) for x in values)
   ids_for_op[connection]=list(values)
   for value in values:
    if value>=0:owners[value].add(connection)
  except (ValueError,SyntaxError,AssertionError,TypeError):
   if len(parse_errors)<4:parse_errors.append({'value_type':type(ids).__name__,'value':str(ids)[:160]})
out.update(kfc_connection_ids=len(owners),ambiguous_kfc_connections=sum(len(v)!=1 for v in owners.values()),link_parse_errors=parse_errors)
host=collections.defaultdict(set)
with open_read(profile/'host/sqlite/runtime.db') as c:
 for stream,task,batch,connection in c.execute('SELECT stream_id,task_id,batch_id,connection_id FROM HostTask'):
  if connection in owners:host[(stream,task,batch)].update(owners[connection])
out.update(matched_host_task_keys=len(host),ambiguous_host_task_keys=sum(len(v)!=1 for v in host.values()))
with open_read(work/'candidates.sqlite') as c:
 boundary_rows=c.execute('SELECT request_iteration,MIN(start_time),COUNT(*) FROM Task WHERE host_task_type=\'MODEL_EXECUTE\' AND model_id=161 GROUP BY request_iteration').fetchall();assert len(boundary_rows)==50 and all(n==127 for _,_,n in boundary_rows);boundaries={i:start for i,start,n in boundary_rows}
 prefix="WITH Boundary(iteration,start) AS (VALUES "+",".join("(?,?)" for _ in boundaries)+") "
 params=tuple(value for pair in sorted(boundaries.items()) for value in pair)
 expected=set(c.execute(prefix+"SELECT DISTINCT t.request_iteration,t.connection_id FROM Boundary b JOIN Task t ON t.request_iteration=b.iteration AND t.start_time<b.start JOIN HcclOp o ON t.connection_id=o.connection_id WHERE t.host_task_type='NOTIFY WAIT' AND o.op_type LIKE '%AicpuKernel'",params))
active={};paired=[];counts=collections.Counter();unmatched_samples=[];after_marker=[]
with open_read(profile/'device_0/sqlite/kfc_info.db') as c:
 for timestamp,stream,task,batch,kind in c.execute('SELECT timestamp,aicpu_stream_id,aicpu_task_id,aicpu_batch_id,type FROM AicpuMasterStreamHcclTask ORDER BY timestamp'):
  index=bisect.bisect_right(starts,timestamp)-1
  if index<0 or timestamp>=ends[index]:continue
  iteration=index+1
  key=(stream,task,batch);mapping=host.get(key,set());counts['events']+=1
  if len(mapping)!=1:
   counts['unmatched_or_ambiguous_events']+=1
   if len(unmatched_samples)<4:unmatched_samples.append({'stream_id':stream,'task_id':task,'batch_id':batch,'type':kind,'owners':len(mapping)})
   continue
  connection=next(iter(mapping));pair_key=(iteration,key)
  if kind==0:
   counts['starts']+=1
   if pair_key in active:counts['duplicate_start']+=1
   active[pair_key]=(timestamp,connection)
  elif kind==1:
   counts['ends']+=1
   first=active.pop(pair_key,None)
   if first is None:counts['end_without_start']+=1;continue
   begin,original=first
   if connection!=original or timestamp<begin:counts['invalid_pairs']+=1;continue
   paired.append((iteration,connection,timestamp-begin))
   if timestamp>boundaries[iteration]:after_marker.append({'iteration':iteration,'op_type':ops[connection][0],'begin_relative_to_decode_us':(begin-boundaries[iteration])/1000,'end_relative_to_decode_us':(timestamp-boundaries[iteration])/1000})
  else:counts['unknown_event_type']+=1
actual={(iteration,connection) for iteration,connection,_ in paired};out.update(event_counts=dict(counts),unclosed_starts=len(active),paired_intervals=len(paired),expected_request_operations=len(expected),paired_request_operations=len(actual),missing_expected_operations=len(expected-actual),unexpected_operations=len(actual-expected),unmatched_key_samples=unmatched_samples)
valid=not parse_errors and not active and actual==expected and not any(counts[key] for key in ('unmatched_or_ambiguous_events','duplicate_start','end_without_start','invalid_pairs','unknown_event_type'))
out['lifecycle_pair_and_operation_coverage_pass']=valid
out['intervals_ending_after_decode_marker']=len(after_marker)
out['after_marker_samples']=after_marker[:8]
summary=collections.defaultdict(list)
for iteration,connection,duration in paired:summary[ops[connection]].append(duration)
out['type_0_to_1_statistics']=[{'op_type':op,'dtype':dtype,'element_count':count,'intervals':len(values),'sum_ms':sum(values)/1e6,'mean_us':sum(values)/len(values)/1000,'min_us':min(values)/1000,'max_us':max(values)/1000} for (op,dtype,count),values in sorted(summary.items())]
import os,re,shutil,subprocess
analysis=Path('/usr/local/Ascend/cann-9.2.2/tools/profiler/profiler_tool/analysis')
if shutil.which('rg'):
 listing=subprocess.run(['rg','-l','get_aicpu_master_stream_hccl_task',str(analysis)],capture_output=True,text=True,timeout=10)
 assert listing.returncode in (0,1)
 files=[Path(x) for x in listing.stdout.splitlines() if x.endswith('.py') and 'msmodel/' not in x]
else:
 files=[]
 for directory,_,names in os.walk(analysis):
  for name in names:
   path=Path(directory)/name
   if path.suffix=='.py' and 'msmodel' not in path.parts and 'get_aicpu_master_stream_hccl_task' in path.read_text(errors='replace'):files.append(path)
out['official_consumer_excerpts']=[]
for path in files[:5]:
 lines=path.read_text().splitlines();tree=ast.parse('\n'.join(lines))
 for method in ast.walk(tree):
  if not isinstance(method,ast.FunctionDef):continue
  body='\n'.join(lines[method.lineno-1:method.end_lineno])
  hits=[i for i in range(method.lineno-1,method.end_lineno) if re.search(r'\.type|TASK_START|TASK_END|KERNEL_START|KERNEL_END',lines[i])]
  if 'get_aicpu_master_stream_hccl_task' not in body and not hits:continue
  if not hits:hits=[i for i in range(method.lineno-1,method.end_lineno) if 'get_aicpu_master_stream_hccl_task' in lines[i]]
  for i in hits[:3]:out['official_consumer_excerpts'].append({'file':str(path.relative_to(analysis)),'method':method.name,'line':i+1,'lines':lines[max(method.lineno-1,i-1):min(method.end_lineno,i+6)]})
  if len(out['official_consumer_excerpts'])>=12:break
 if len(out['official_consumer_excerpts'])>=12:break
missing=sorted(expected-actual)
out['missing_per_request']=dict(collections.Counter(iteration for iteration,connection in missing))
out['missing_op_types']=dict(collections.Counter(ops[connection][0] for iteration,connection in missing))
all_pairs=collections.defaultdict(list);begins={}
with open_read(profile/'device_0/sqlite/kfc_info.db') as c:
 for timestamp,stream,task,batch,kind in c.execute('SELECT timestamp,aicpu_stream_id,aicpu_task_id,aicpu_batch_id,type FROM AicpuMasterStreamHcclTask ORDER BY timestamp'):
  key=(stream,task,batch);mapping=host.get(key,set())
  if len(mapping)!=1:continue
  owner=next(iter(mapping))
  if kind==0:begins[key]=(timestamp,owner)
  elif kind==1:
   first=begins.pop(key,None)
   if first is not None and first[1]==owner:all_pairs[owner].append((first[0],timestamp))
out['missing_samples']=[]
with open_read(work/'candidates.sqlite') as c:
 for iteration,connection in missing[:8]:
  wait=c.execute("SELECT start_time,duration FROM Task WHERE request_iteration=? AND connection_id=? AND host_task_type='NOTIFY WAIT'",(iteration,connection)).fetchall()
  assert len(wait)==1
  start,duration=wait[0];intervals=all_pairs.get(connection,[])
  nearest=min(intervals,key=lambda value:abs(value[0]-start)) if intervals else None
  item={'iteration':iteration,'connection_id':connection,'op_type':ops[connection][0],'kfc_connection_ids':ids_for_op.get(connection,[]),'whole_collection_interval_count_for_connection':len(intervals),'notify_wait_duration_us':duration/1000}
  if nearest:item.update(nearest_begin_minus_notify_start_us=(nearest[0]-start)/1000,nearest_end_minus_notify_end_us=(nearest[1]-start-duration)/1000)
  out['missing_samples'].append(item)
path=analysis/'mscalculate/hccl/kfc_calculator.py';text=path.read_text();lines=text.splitlines();tree=ast.parse(text)
out['kfc_calculator_source_text_sha256']=hashlib.sha256(text.encode()).hexdigest()
out['kfc_calculator_imports']=[{'module':n.module,'names':[x.name for x in n.names]} for n in tree.body if isinstance(n,ast.ImportFrom)]
out['kfc_calculator_methods']=[n.name for n in ast.walk(tree) if isinstance(n,ast.FunctionDef)]
out['refiner_tail_excerpts']=[]
for n in ast.walk(tree):
 if isinstance(n,ast.FunctionDef) and n.name=='_refine_kernel_times_with_master_stream':
  start=max(n.lineno-1,n.end_lineno-8)
  out['refiner_tail_excerpts'].append({'method':n.name,'line':start+1,'lines':lines[start:n.end_lineno]})
out['elapsed_seconds']=time.time()-out['observed_unix'];output=json.dumps(out);assert len(output.encode())<36000;print(output)
