"""Read-only native pair decomposition and sender/receiver tail arbitration."""
from connection import *
from pathlib import Path
import sys,math,hashlib,collections
from tight_physical_analysis import correct,group_of,send_lane
from quiet_pair_math import decompose
sdk=evidence/'sdk';sdk_sha='08a18780ee0c9453878b1f4d2a29dfaf6c3f9216'
assert subprocess.check_output(['git','-C',str(sdk),'rev-parse','HEAD'],text=True).strip()==sdk_sha
sys.path.insert(0,str(sdk/'tools/profiling/python'))
from tilexr_profiling.records import load_record_files
index=json.loads((evidence/'tight-skew-input-index.json').read_text());assert len(index)==4
assert {i['schedule_iteration'] for i in index}==set(range(4))
label=args['label'];assert re.fullmatch('[A-Za-z0-9_.-]+',label) and {i['label'] for i in index}=={label}
saved=json.loads((evidence/'cases'/(label+'-summary.json')).read_text());assert saved['status']=='PASS'
assert saved['case']['send_window']==1 and saved['case']['split_copy']==0 and saved['case']['primary_1024']==768
binding=json.loads((evidence/(label+'-capture-binding.json')).read_text())
inventory={(r['capture'],r['rank']):r['sha256'] for r in binding['inventory']}
assert len(inventory)==256
assert binding['result']['mapping_fingerprint']=='6df351b52935208dfcab00a899a8fe19847a21ed59054dd2005c392ede421476'
q32={};models={};schedules={}
for rank in range(64):
 for line in (evidence/'cases'/label/('rank'+str(rank)+'.log')).read_text().splitlines():
  fields=dict(re.findall(r'(\w+)=([^ ]+)',line))
  if line.startswith('CLOCK_DEVICE_MODEL '):assert rank not in q32;q32[rank]={k:int(v) for k,v in fields.items()}
  if line.startswith('CLOCK_MODEL '):assert rank not in models;models[rank]=fields
  if line.startswith('CLOCK_SCHEDULE '):assert rank not in schedules;schedules[rank]={k:int(v) for k,v in fields.items()}
assert set(q32)==set(models)==set(schedules)==set(range(64))
assert all(m['cyclesPerSecond']==10**9 for m in q32.values())
def stats(values):
 v=sorted(values)
 if not v:return dict(n=0)
 assert all(math.isfinite(x) for x in v)
 def at(p):
  x=(len(v)-1)*p;i=int(x);return v[i]+(v[min(i+1,len(v)-1)]-v[i])*(x-i)
 return dict(n=len(v),min=v[0],median=at(.5),p95=at(.95),max=v[-1])
def describe(rows):
 metrics={key[:-3]+'_us':stats([row[key]/1000 for row in rows if key in row]) for key in sorted({key for row in rows for key in row if key.endswith('_ns')})}
 inherited=[row for row in rows if 'delta_g2_quiet_end_ns' in row]
 # Some sets can contain non-G3 rows, so inherited terms use their own denominator.
 for key in ['delta_g2_quiet_end_ns','delta_g2_to_g3_gap_ns']:
  if inherited:metrics[key[:-3]+'_us']=stats([row[key]/1000 for row in inherited])
 nonzero=[row for row in inherited if row['delta_g2_quiet_end_ns'] and row['delta_put_begin_ns']]
 return dict(pairs=len(rows),primary_quiet_later_count=sum(row['delta_quiet_end_ns']>0 for row in rows),
  primary_quiet_later_fraction=sum(row['delta_quiet_end_ns']>0 for row in rows)/len(rows) if rows else None,
  equal_quiet_count=sum(row['delta_quiet_end_ns']==0 for row in rows),g2_inheritance_pairs=len(inherited),
  same_sign_g2_and_put_begin_count=sum(row['delta_g2_quiet_end_ns']*row['delta_put_begin_ns']>0 for row in nonzero),
  same_sign_nonzero_denominator=len(nonzero),metrics=metrics)
native_rows=[];rank_tails=[];capture_results=[];tail_by_iteration={}
for item in sorted(index,key=lambda i:i['schedule_iteration']):
 iteration=item['schedule_iteration'];assert item['ordinal']==iteration
 cap=Path(item['cap']);old=json.loads((cap/'tight-physical-analysis.json').read_text())
 assert old['summary']['health']=='complete' and old['summary']['physical']['physical_cq_routes']==7616
 assert old['summary']['schedule_iteration']==iteration and old['summary']['capture']==item['capture']
 spans={kind:{} for kind in ['send','quiet','ready']};kernels={}
 records=[cap/('rank-'+str(rank)+'.records.bin') for rank in range(64)]
 for rank,path in enumerate(records):assert hashlib.sha256(path.read_bytes()).hexdigest()==inventory[item['capture'],rank]
 for file in load_record_files(records):
  assert str(file.capture_id)==item['capture']
  for stream in file.streams:
   rank=stream.id>>16;lane=stream.id&65535;values={}
   for event in stream.records:assert event.event_id not in values;values[event.event_id]=event.timestamp
   assert 1 in values and 2 in values and (rank,lane) not in kernels
   kernels[rank,lane]=(correct(q32[rank],values[1]),correct(q32[rank],values[2]))
   for kind,base in [('send',2000),('quiet',3000),('ready',4000)]:
    for peer in range(64):
     lo=values.get(base+2*peer);hi=values.get(base+2*peer+1)
     if lo is None and hi is None:continue
     assert lo is not None and hi is not None and peer!=rank and lo<=hi
     if kind in ('send','quiet'):
      route=lane//16;assert lane<32 and lane==send_lane(rank,peer,route);key=(rank,peer,route)
     else:assert lane==32+peer%16;key=(rank,peer)
     assert key not in spans[kind];spans[kind][key]=(lane,correct(q32[rank],lo),correct(q32[rank],hi))
 all_routes={(s,d,t) for s in range(64) for d in range(64) if s!=d for t in (0,1)}
 physical={key for key in all_routes if key[2]==0 or key[0]//8!=key[1]//8}
 assert set(spans['send'])==all_routes and set(spans['quiet'])==physical and len(physical)==7616
 assert set(spans['ready'])=={(d,s) for s in range(64) for d in range(64) if s!=d}
 by_core={}
 for (src,dst,route),quiet in spans['quiet'].items():
  key=(src,quiet[0],group_of(src,dst));assert key not in by_core;by_core[key]=(dst,quiet[2])
 def pair(src,dst):
  if (src,dst,1) not in spans['quiet']:return None
  routes=[]
  for route in (0,1):
   put=spans['send'][src,dst,route];quiet=spans['quiet'][src,dst,route]
   routes.append(dict(put_begin=put[1],put_end=put[2],quiet_end=quiet[2],core=put[0]))
  group=group_of(src,dst);prior0=prior1=None;previous_peer=None
  if group==3:
   p0,prior0=by_core[src,routes[0]['core'],2];p1,prior1=by_core[src,routes[1]['core'],2]
   assert p0==p1;previous_peer=p0
  row=dict(iteration=iteration,src=src,dst=dst,group=group,remote=src//8!=dst//8,previous_g2_peer=previous_peer,
      primary_core=routes[0]['core'],secondary_core=routes[1]['core'])
  row.update(decompose(routes[0],routes[1],prior0,prior1))
  ready=spans['ready'][dst,src][2]
  row['cross_card_ready_minus_latest_sender_quiet_ns']=ready-max(route['quiet_end'] for route in routes)
  return row
 g3=[pair(src,dst) for src in range(64) for dst in range(64) if src!=dst and group_of(src,dst)==3]
 assert len(g3)==960 and all(row is not None for row in g3)
 distribution=collections.Counter();last_rows=[];last_g3=[];missing=[];ties=[];tails=[]
 old_rank={row['rank']:row for row in old['rank_rows']};assert set(old_rank)==set(range(64))
 for rank in range(64):
  ready=[(peer,span[2]) for (dst,peer),span in spans['ready'].items() if dst==rank]
  latest=max(value for peer,value in ready);last_peers=sorted(peer for peer,value in ready if value==latest)
  peer=last_peers[0];group=group_of(rank,peer);remote=rank//8!=peer//8
  distribution['g'+str(group)]+=1;distribution['remote' if remote else 'intranode']+=1
  if len(last_peers)>1:ties.append(dict(rank=rank,peers=last_peers))
  row=pair(peer,rank)
  if row is None:missing.append(dict(rank=rank,src=peer,group=group,reason='intranode secondary has no physical CQ; no zero fill'))
  else:
   row=dict(row,last_ready_receiver=rank,last_ready_peer_ties=last_peers)
   last_rows.append(row)
   if group==3:last_g3.append(row)
  sender=max(((span[2],dst,route) for (src,dst,route),span in spans['quiet'].items() if src==rank))
  recv_exit=max(kernels[rank,lane][1] for lane in range(32,48))
  assert recv_exit==old_rank[rank]['receive_exit_ref']
  tail=dict(rank=rank,iteration=iteration,max_send_quiet_ref=sender[0],max_send_quiet_peer=sender[1],
      max_send_quiet_route=sender[2],max_send_quiet_group=group_of(rank,sender[1]),recv_exit_ref=recv_exit,
      send_minus_recv_ns=sender[0]-recv_exit,later_ref=max(sender[0],recv_exit),
      later_kind='send' if sender[0]>recv_exit else 'receive' if sender[0]<recv_exit else 'equal',
      g0_first_begin_ref=old_rank[rank]['g0_first_begin_ref'],g0_first_end_ref=old_rank[rank]['g0_first_end_ref'])
  tails.append(tail);tail_by_iteration[iteration,rank]=tail
 native_rows.append(dict(iteration=iteration,all_g3=g3,last_ready_pairable=last_rows,last_ready_missing_cq=missing,last_ready_ties=ties))
 rank_tails+=tails
 metrics=stats([row['send_minus_recv_ns']/1000 for row in tails])
 result=dict(iteration=iteration,capture=item['capture'],
  last_ready_distribution=dict(ranks=64,groups={str(g):distribution['g'+str(g)] for g in range(4)},
      intranode=distribution['intranode'],remote=distribution['remote'],ties_rank_count=len(ties),tie_policy='lowest source peer selected per receiver; all ties retained',unpairable_secondary_cq=len(missing)),
  all_g3=describe(g3),last_ready_all_pairable=describe(last_rows),last_ready_g3=describe(last_g3),
  send_vs_receive_tail=dict(send_later=sum(row['later_kind']=='send' for row in tails),
      receive_later=sum(row['later_kind']=='receive' for row in tails),equal=sum(row['later_kind']=='equal' for row in tails),send_minus_receive_us=metrics))
 capture_results.append(result);print(json.dumps(result),flush=True)
cross_rows=[];cross_summary=[]
for iteration in range(3):
 subset=[]
 for rank in range(64):
  before=tail_by_iteration[iteration,rank];after=tail_by_iteration[iteration+1,rank]
  lo=after['g0_first_begin_ref']-before['later_ref'];hi=after['g0_first_end_ref']-before['later_ref'];assert 0<=lo<=hi
  subset.append(dict(rank=rank,from_iteration=iteration,to_iteration=iteration+1,later_kind=before['later_kind'],
      later_to_next_G0_begin_ns=lo,later_to_next_G0_end_ns=hi,send_minus_recv_ns=before['send_minus_recv_ns']))
 cross_rows+=subset
 cross_summary.append(dict(from_iteration=iteration,to_iteration=iteration+1,ranks=64,
     later_to_next_G0_begin_us=stats([row['later_to_next_G0_begin_ns']/1000 for row in subset]),
     later_to_next_G0_end_us=stats([row['later_to_next_G0_end_ns']/1000 for row in subset]),
     later_send_count=sum(row['later_kind']=='send' for row in subset),
     largest_gaps=sorted(subset,key=lambda row:-row['later_to_next_G0_begin_ns'])[:3]))
result=dict(label=label,library_revision='bc27e50b6f83de0835d829d90563520881e6eb6c',analyzer_revision=sdk_sha,
    captures=capture_results,cross_round_summary=cross_summary,
    model_max_rms_cycles=max(float(m['rms']) for m in models.values()),model_max_rate_se=max(float(m['rate_se']) for m in models.values()),
    scope='Each signed identity is checked in integer reference cycles per source/destination pair before aggregation. Marginal medians/P95 do not add. QuietEnd is source-core CQ reclamation observation, Ready is receiver first observation, and cross-card differences retain clock-model error; no exact network latency or OFF performance claim. Missing intranode secondary CQ is excluded explicitly, never zero-filled. Profiling receive end precedes final writer publication.')
full=dict(summary=result,pairs=native_rows,rank_tails=rank_tails,cross_round_rows=cross_rows)
path=evidence/(label+'-lastready-full.json');payload=json.dumps(full,indent=2);path.write_text(payload)
target=shared+'/summary/'+label+'-lastready-full.json'
p=cloud(0,'cat > '+target,payload.encode(),timeout=120);assert p.returncode==0
(evidence/(label+'-lastready-summary.json')).write_text(json.dumps(result,indent=2))
print(json.dumps(dict(label=label,cross_round_summary=cross_summary,model_max_rms_cycles=result['model_max_rms_cycles'],model_max_rate_se=result['model_max_rate_se'],shared=target,artifact_sha256=hashlib.sha256(payload.encode()).hexdigest(),scope=result['scope'])),flush=True)
