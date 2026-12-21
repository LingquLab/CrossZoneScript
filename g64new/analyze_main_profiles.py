"""Persist existing ON captures, validate SDK08 completeness, then analyze spans."""
from connection import *
from control_fanout import fanout
import base64,tarfile,io,sys,statistics,math,csv,uuid,hashlib,os,gc
sdk=evidence/'sdk';tool_revision='08a18780ee0c9453878b1f4d2a29dfaf6c3f9216'
assert subprocess.check_output(['git','-C',str(sdk),'rev-parse','HEAD'],text=True).strip()==tool_revision
sys.path.insert(0,str(sdk/'tools/profiling/python'))
from tilexr_profiling.manifest import merge_manifest_shards,mapping_fingerprint
from tilexr_profiling.records import load_record_files
mapping=evidence/'mainbc27.mapping.json';fingerprint=mapping_fingerprint(mapping)
profile_root=Path.cwd()/'gp'/config['job_id'][:8]/'bc27';profile_root.mkdir(parents=True,exist_ok=True)
(evidence/'profile-location.json').write_text(json.dumps(dict(root=str(profile_root),reason='short path avoids Windows MAX_PATH during original sidecar extraction'),indent=2))
all_summaries=[];inputs=[]
def stats(v):
 s=sorted(v)
 if not s:return dict(n=0)
 def pct(p):
  a=(len(s)-1)*p;i=int(a);j=math.ceil(a);return s[i]+(s[j]-s[i])*(a-i)
 return dict(n=len(s),min=s[0],median=pct(.5),p95=pct(.95),p99=pct(.99),max=s[-1])
for label in args['labels']:
 assert re.fullmatch('[A-Za-z0-9_.-]+',label)
 saved=json.loads((evidence/'cases'/(label+'-summary.json')).read_text());assert saved['status']=='PASS'
 case=saved['case'];assert case['send_window']==1
 dest=profile_root/('p'+str(case['primary_1024']));dest.mkdir(exist_ok=True)
 remote=r'''
from pathlib import Path
import os,json,tarfile,io,base64,shutil,hashlib
source=Path(SOURCE)/'profile'
index=os.environ['MA_CURRENT_INSTANCE_NAME'].rsplit('worker-',1)[-1];assert index.isdigit()
target=Path(SHARED)/'nodes'/('worker-'+index)/'results'/LABEL/'profile'
for path in source.rglob('*'):
 if not path.is_file():continue
 relative=path.relative_to(source);out=target/relative;out.parent.mkdir(parents=True,exist_ok=True)
 if out.exists():assert hashlib.sha256(out.read_bytes()).digest()==hashlib.sha256(path.read_bytes()).digest()
 else:shutil.copy2(path,out)
buffer=io.BytesIO()
with tarfile.open(fileobj=buffer,mode='w:gz') as archive:archive.add(source,arcname='profile')
print('__PROFILE_ARCHIVE__'+base64.b64encode(buffer.getvalue()).decode())
'''.replace('SOURCE',repr(base+'/results/'+label)).replace('SHARED',repr(shared)).replace('LABEL',repr(label))
 retained=[evidence/(label+'-raw-capture-'+str(i)+'.out') for i in range(8)]
 if all(path.is_file() for path in retained):
  nodes=[dict(stdout=base64.b64encode(path.read_bytes()).decode()) for path in retained]
  assert all(b'__PROFILE_ARCHIVE__' in path.read_bytes() for path in retained)
 else:nodes=fanout(shlex.join(['python3','-c',remote]),timeout=120,label=label+'-raw-capture')
 for node,row in enumerate(nodes):
  raw=base64.b64decode(base64.b64decode(row['stdout']).rsplit(b'__PROFILE_ARCHIVE__',1)[1]);(dest/('node'+str(node)+'.tgz')).write_bytes(raw)
  with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as archive:
   for m in archive:
    assert not m.name.startswith('/') and '..' not in Path(m.name).parts
    if m.isdir():continue
    assert m.isfile()
    path=dest/m.name;payload=archive.extractfile(m).read()
    if path.exists():assert path.read_bytes()==payload
    else:path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(payload)
 models={};q32={};schedules={};ages=[]
 for log in (evidence/'cases'/label).glob('rank*.log'):
  rank=int(re.fullmatch(r'rank(\d+)\.log',log.name).group(1))
  for line in log.read_text().splitlines():
   fields=dict(re.findall(r'(\w+)=([^ ]+)',line))
   if line.startswith('CLOCK_MODEL '):assert rank not in models;models[rank]=fields
   if line.startswith('CLOCK_DEVICE_MODEL '):assert rank not in q32;q32[rank]={k:int(v) for k,v in fields.items()}
   if line.startswith('CLOCK_SCHEDULE '):assert rank not in schedules;schedules[rank]={k:int(v) for k,v in fields.items()}
   if line.startswith('CONFIG_START '):ages.append(float(fields['oldest_model_age_s']))
 assert set(models)==set(q32)==set(schedules)==set(range(64))
 assert len({s['reference_target'] for s in schedules.values()})==1
 assert max(ages)<240
 for ordinal in range(4):
  expected=json.loads((evidence/'cases'/(label+'-expected')/(str(ordinal)+'.json')).read_text());capture=expected['capture_id'];cap=dest/'profile'/capture
  records=[cap/('rank-'+str(rank)+'.records.bin') for rank in range(64)];assert all(p.is_file() for p in records)
  shards=[]
  for rank in range(64):
   candidates=list(cap.glob('rank-'+str(rank)+'.records.bin.manifest-*.json'));assert candidates
   shards.append(max(candidates,key=lambda p:int(re.search(r'manifest-(\d+)\.json',p.name).group(1))))
  merged=merge_manifest_shards(expected,shards,mapping);manifest=cap/'merged-manifest.json';manifest.write_text(json.dumps(merged,separators=(',',':')))
  report=dest/'reports'/(str(ordinal)+'-'+uuid.uuid4().hex[:8]);report.parent.mkdir(exist_ok=True)
  command=[sys.executable,'-m','tilexr_profiling','--mapping',str(mapping),'--manifest',str(manifest),'--output-dir',str(report),'--artifacts','perfetto','markdown','json']
  for record in records:command+=['--records',str(record)]
  p=subprocess.run(command,env=dict(os.environ,PYTHONPATH=str(sdk/'tools/profiling/python')),capture_output=True,timeout=240)
  (cap/'sdk-analysis.out').write_bytes(p.stdout);(cap/'sdk-analysis.err').write_bytes(p.stderr)
  assert p.returncode==0,p.stderr.decode(errors='replace')[-1200:]
  analysis=json.loads((report/'analysis.json').read_text());provenance=analysis['provenance'];coverage=provenance['completeness']
  assert provenance['status']==provenance['health_status']=='complete'
  assert coverage['expected_stream_count']==coverage['usable_stream_count']==3072 and coverage['missing_stream_count']==coverage['dropped_record_count']==0
  files=load_record_files(records);streams=[stream for file in files for stream in file.streams]
  assert len(streams)==3072 and {s.id for s in streams}=={p['stream_id'] for p in expected['participants']}
  assert all(s.complete and not s.overflow and s.dropped_count==0 for s in streams)
  sends={};cqs={};ready={};submit={};wait={};ends={r:[] for r in range(64)};stage={};late=[]
  for file in files:
   assert str(file.capture_id)==capture
   for stream in file.streams:
    rank=stream.id>>16;lane=stream.id&65535;values={}
    for record in stream.records:assert record.event_id not in values;values[record.event_id]=record.timestamp
    for event_id in values:
     for base_id in [1000,2000,3000,4000,5000,6000,7000,8000,9000,10000,11000]:
      if base_id<=event_id<base_id+256:assert (event_id-base_id)//2<64, 'unexpected physical peer event'
    if 2 in values:ends[rank].append(values[2])
    for kind,event in [('clock_wait',1000),('send',2000),('cq',3000),('ready',4000),('submit',6000),('sdma_wait',11000)]:
     for peer in range(64):
      begin=values.get(event+2*peer);end=values.get(event+2*peer+1)
      if begin is None or end is None:continue
      assert peer!=rank and end>=begin
      distance=min((peer-rank)%64,(rank-peer)%64);group=(distance-1)//8
      key=(rank,peer,lane//16) if kind in ['send','cq','clock_wait'] else (rank,peer)
      stage.setdefault(kind,[]).append((end-begin)/1000)
      if kind=='send':assert key not in sends;sends[key]=(lane,begin,end)
      elif kind=='cq':assert key not in cqs;cqs[key]=(lane,begin,end)
      elif kind=='ready':assert key not in ready;ready[key]=(lane,begin,end)
      elif kind=='submit':assert key not in submit;submit[key]=(lane,begin,end)
      elif kind=='sdma_wait':assert key not in wait;wait[key]=(lane,begin,end)
      elif kind=='clock_wait':
       s=schedules[rank];target=s['base']+(ordinal+1)*s['period']+(0 if group==0 else s['first_gap']+(group-1)*s['gap']);late.append((end-target)/1000)
  expected_cq={(r,p,route) for r in range(64) for p in range(64) if p!=r for route in [0,1] if route==0 or r//8!=p//8}
  assert set(cqs)==expected_cq and len(cqs)==7616
  selected={key:sends[key] for key in cqs};assert len(selected)==7616
  plan=[next(iter(schedules.values()))['reference_target'],ordinal+1,case['first_gap_us']*1000,case['gap_us']*1000]
  lines=[' '.join(map(str,plan))]
  for r in range(64):
   m=q32[r];lines.append(' '.join(map(str,[r,m['version'],m['localAnchor'],m['referenceAnchor'],m['rateCorrectionQ32'],m['cyclesPerSecond']])))
  for (r,peer,route),(core,begin,end) in sorted(selected.items()):lines.append(f'{r} {core} {peer} {begin} {end}')
  input_file=cap/'skew-input.txt';input_file.write_text('\n'.join(lines)+'\n');inputs.append(dict(label=label,ordinal=ordinal,capture=capture,input=str(input_file),cap=str(cap)))
  route_totals={r:[0,0] for r in range(64)}
  for metric in merged['stage_metrics']:
   if metric['stage']=='send_all' and metric.get('status','known')=='known':
    lane=metric['stream_id']&65535;rank=metric['stream_id']>>16
    assert lane<32;route_totals[rank][lane//16]+=metric['bytes']
  ratio=case['primary_1024'];primary=112*1024**2+56*ratio*16384;secondary=56*(1024-ratio)*16384
  assert all(pair==[primary,secondary] for pair in route_totals.values())
  pair_gaps=[];g3route={0:[],1:[]};previous_gaps=[]
  for rank in range(64):
   for peer in range(64):
    if peer==rank:continue
    d=min((peer-rank)%64,(rank-peer)%64);g=(d-1)//8
    if g==3 and rank//8!=peer//8:
     pair_gaps.append((cqs[(rank,peer,0)][2]-cqs[(rank,peer,1)][2])/1000)
     for route in [0,1]:g3route[route].append((cqs[(rank,peer,route)][2]-cqs[(rank,peer,route)][1])/1000)
   for core in range(32):
    lane_values=sorted(((min((peer-rank)%64,(rank-peer)%64)-1)//8,peer,span) for (r,peer,route),span in selected.items() if r==rank and span[0]==core)
    for (g0,p0,s0),(g1,p1,s1) in zip(lane_values,lane_values[1:]):
     if g1==g0+1:previous_gaps.append((s1[1]-cqs[(rank,p0,core//16)][2])/1000)
  channels=[];special=[]
  for rank in range(64):
   for lane in range(32,48):
    channel=sorted((span[1],peer) for (r,peer),span in submit.items() if r==rank and span[0]==lane)
    assert len(channel)<=4
    for (_,prior),(_,peer) in zip(channel,channel[1:]):
     end=wait[(rank,prior)][2];r_end=ready[(rank,peer)][2];s_begin=submit[(rank,peer)][1]
     row=dict(submit_minus_ready_us=(s_begin-r_end)/1000,submit_minus_previous_wait_us=(s_begin-end)/1000,ready_minus_previous_wait_us=(r_end-end)/1000)
     channels.append(row)
     d0=min((prior-rank)%64,(rank-prior)%64);d1=min((peer-rank)%64,(rank-peer)%64)
     if d0==d1 and d0 in [8,16,24]:special.append(row)
  last_ready=[]
  for rank in range(64):
   assert ends[rank];last_ready.append((max(ends[rank])-max(span[2] for (r,p),span in ready.items() if r==rank))/1000)
  summary=dict(label=label,ordinal=ordinal,capture=capture,library_revision='bc27e50b6f83de0835d829d90563520881e6eb6c',analyzer_revision=tool_revision,skew_revision='683decec47eddb8f1632155e78695743b6c7fa46',mapping_fingerprint=fingerprint,coverage=coverage,health=provenance['health_status'],physical_cq_routes=len(cqs),planned_bytes_per_rank=dict(primary=primary,secondary=secondary,scope='planned movement payload, includes intranode primary; not counters'),stage_us={k:stats(v) for k,v in stage.items()},wait_end_minus_deadline_us=stats(late),g3_primary_minus_secondary_quiet_end_us=stats(pair_gaps),g3_route_quiet_us={str(k):stats(v) for k,v in g3route.items()},same_core_previous_cq_end_to_next_send_us=stats(previous_gaps),last_ready_to_kernel_exit_us=stats(last_ready),channel_reuse={key:stats([row[key] for row in channels]) for key in ['submit_minus_ready_us','submit_minus_previous_wait_us','ready_minus_previous_wait_us']},special_same_group_distance_8_16_24={key:stats([row[key] for row in special]) for key in ['submit_minus_ready_us','submit_minus_previous_wait_us','ready_minus_previous_wait_us']},model_max_rms_cycles=max(float(m['rms']) for m in models.values()),model_max_rate_se=max(float(m['rate_se']) for m in models.values()),model_age_s=max(ages),report=str(report),limitations='ON timing includes instrumentation; per-card duration units assume recorded 1GHz. W1 quiet end is a CQ observation, not necessarily physical completion; future W>1 quiet is only reclaim upper bound. Model error and Q32 quantization remain. No wire-counter utilization inferred.')
  assert all(m['cyclesPerSecond']==10**9 for m in q32.values())
  (cap/'physical-analysis.json').write_text(json.dumps(summary,indent=2));all_summaries.append(summary)
  compact={k:summary[k] for k in ['label','ordinal','capture','coverage','health','physical_cq_routes','planned_bytes_per_rank','g3_primary_minus_secondary_quiet_end_us','g3_route_quiet_us','last_ready_to_kernel_exit_us','special_same_group_distance_8_16_24','model_max_rms_cycles','model_age_s','report']}
  print(json.dumps(compact),flush=True);del files,streams;gc.collect()
(evidence/'skew-input-index.json').write_text(json.dumps(inputs,indent=2))
(profile_root/'main-summary.json').write_text(json.dumps(all_summaries,indent=2))
