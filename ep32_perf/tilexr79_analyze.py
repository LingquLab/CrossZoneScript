"""Postprocess only same-core EP16 durations; never treat cross-core SYS_CNT spans as task time."""
import collections,csv,json,pathlib,statistics,struct

PAIR_IDS={60:(61,'source_planning'),12:(13,'planning'),1540:(1541,'route_publish'),
          1542:(1543,'route_read_including_wait'),1544:(1545,'receiver_drain'),
          1546:(1547,'sender_drain'),1552:(1553,'source_plan_compute'),
          1554:(1555,'relay_plan_compute'),1556:(1557,'relay_route_wait'),
          1000:(1001,'round_sync_including_AIV_barrier'),1002:(1003,'UB_reuse_wait'),
          1004:(1005,'watch_window'),1520:(1521,'receiver_info_sync'),64:(65,'send_issue')}

def group(core):return 'sender' if core<24 else 'receiver_lower' if core<40 else 'core40' if core==40 else 'receiver_upper'
def phase_records(data,core,start,end):
 events=list(struct.iter_unpack('<QQ',data));stacks=collections.defaultdict(list);rows=[];points={};issue=0
 ending={b:a for a,(b,_) in PAIR_IDS.items()}
 for packed,tick in events:
  event=packed&0xffff
  if not start<=tick<=end:raise ValueError('Event outside its own core interval')
  points.setdefault(event,[]).append(tick)
  if event in ending:
   begin_event=ending[event]
   if not stacks[begin_event]:raise ValueError('Missing stage start')
   begin=stacks[begin_event].pop();name=PAIR_IDS[begin_event][1]
   if name=='planning':name='receiver_planning' if core>=24 else 'relay_planning_including_route'
   if name=='send_issue' and core<24:
    name='source_firsthop_and_direct_issue' if issue==0 else 'relay_token_output_issue';issue+=1
   if tick<begin:raise ValueError('Negative same-core interval')
   rows.append({'stage':name,'total_ticks':tick-begin})
  if event in PAIR_IDS:stacks[event].append(tick)
 if any(stacks.values()):raise ValueError('Unclosed stage pair')
 if core>=24 and 1004 in points and 1142 in points:
  begin=points[1004][0];last=points[1142][-1]
  if last<begin:raise ValueError('Receiver envelope reversed')
  rows.append({'stage':'receive_poll_load_output','total_ticks':last-begin})
  if 1140 in points:rows.append({'stage':'receive_to_first_ready','total_ticks':points[1140][0]-begin})
 return rows

def stats(values):
 return {'samples':len(values),'mean_ticks':statistics.mean(values),'median_ticks':statistics.median(values),
         'min_ticks':min(values),'max_ticks':max(values),'assumed_us_mean':statistics.mean(values)/1000}

def analyze(output,warmup,measured,mode):
 output=pathlib.Path(output);core_rows=[];phase_rows=[];longest=[]
 for rank in range(16):
  directory=output/f'rank{rank}';rounds=[json.loads(x) for x in (directory/'rounds.jsonl').read_text().splitlines()];assert len(rounds)==warmup+measured
  events=(directory/'events.bin').open('rb') if mode=='full' else None
  try:
   for index,item in enumerate(rounds):
    assert item['verified'] and item['logical_input'] and len(item['cores'])==56
    if index<warmup:continue
    local=[]
    for core,(begin,end) in enumerate(item['cores']):
     assert begin<end
     row={'rank':rank,'round':index,'core':core,'group':group(core),'start_tick':begin,'end_tick':end,'duration_ticks':end-begin,'assumed_us':(end-begin)/1000}
     local.append(row);core_rows.append(row)
     if events:
      offset,count=item['event_ranges'][core];events.seek(offset);raw=events.read(count*16);assert len(raw)==count*16
      accumulated=collections.defaultdict(list)
      for phase in phase_records(raw,core,begin,end):accumulated[phase['stage']].append(phase['total_ticks'])
      for stage,values in accumulated.items():phase_rows.append({'rank':rank,'round':index,'core':core,'group':group(core),'stage':stage,'occurrences':len(values),'total_ticks':sum(values),'assumed_us':sum(values)/1000})
    longest.append(max(local,key=lambda x:x['duration_ticks']))
  finally:
   if events:events.close()
 for name,rows in [('same-core.csv',core_rows),('same-core-stages.csv',phase_rows)]:
  if rows:
   with (output/name).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
 grouped=collections.defaultdict(list)
 for row in core_rows:grouped[(row['group'],'core_total')].append(row['duration_ticks'])
 for row in phase_rows:grouped[(row['group'],row['stage'])].append(row['total_ticks'])
 summary=[{'group':g,'stage':s,**stats(values)} for (g,s),values in sorted(grouped.items())]
 counts=collections.Counter((x['group'],x['core']) for x in longest)
 result={'profile_mode':mode,'same_core_records':len(core_rows),'per_group_stage':summary,
         'longest_local_duration_counts':[[g,c,n] for (g,c),n in counts.most_common()],
         'missing_measurements':['MTE2 submission counters/bytes','MTE3 submission counters/bytes','separate first-hop/direct whole-phase intervals','separate epoch join interval'],
         'absent_operations':['DeepEP-specific LL send_counts/int64 expert totals conversion'],
         'formal_task_duration':None,
         'limits':'raw same-core differences only; us assumes1GHz; nested intervals overlap; full events perturb timing; AIV round sync is inside core_total; external RoundBarrier is separate; longest duration is not global critical path'}
 (output/'same-core-summary.json').write_text(json.dumps(result,indent=2));return result
