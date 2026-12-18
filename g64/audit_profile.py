# Copyright (c) 2026 TileXR Project.
# 独立收集四机采样，用统一SDK核验预期参与者并按实际组划分网络/Ready/SDMA时间。
from pathlib import Path
from connection import *
ns={"cloud":lambda i,cmd,**kw:cloud(i,cmd,kw.get("input"),kw.get("timeout",120))}
import argparse,json,shlex,base64,tarfile,io,re,sys,subprocess,math,statistics,gc,time,uuid
a=argparse.ArgumentParser();a.add_argument('--args-file',type=Path,required=True);args=json.loads(a.parse_args().args_file.read_text())
base=base
source=root/'g64-evidence/sdk'
if args.get('tool_revision'):
 assert re.fullmatch('[0-9a-f]{40}',args['tool_revision'])
 source=root/'g64-evidence/sdk'
 assert subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()==args['tool_revision']
sys.path.insert(0,str(source/'tools/profiling/python'))
from tilexr_profiling.manifest import merge_manifest_shards
from tilexr_profiling.records import load_record_files
mapping=source/'src/collectives/kernels/tilexr_alltoall_a5.mapping.json'
def percentile(values,p):
 values=sorted(values)
 if not values:return None
 x=(len(values)-1)*p;lo=int(x);hi=math.ceil(x)
 return values[lo]+(values[hi]-values[lo])*(x-lo)
def stats(v):
 return {'n':len(v),'p50_us':percentile(v,.5),'p95_us':percentile(v,.95),'p99_us':percentile(v,.99),'max_us':max(v) if v else None}
summaries=[]
for label in args['labels']:
 assert re.fullmatch('[a-zA-Z0-9_.-]+',label)
 destination=root/'g64-evidence/profile-evidence'/label;destination.mkdir(parents=True,exist_ok=True)
 for i in range(8):
  command='set -e; echo PROFBEGIN; tar czf - -C '+base+'/results/'+label+' profile | base64 -w0; echo; echo PROFEND'
  p=ns['cloud'](i,command,capture_output=True,timeout=120)
  (destination/('fetch-node%d.err'%i)).write_bytes(p.stderr);assert p.returncode==0
  archive=base64.b64decode(p.stdout.split(b'PROFBEGIN')[-1].split(b'PROFEND')[0])
  (destination/('node%d.tgz'%i)).write_bytes(archive)
  with tarfile.open(fileobj=io.BytesIO(archive),mode='r:gz') as t:
   for member in t:
    if member.isdir():continue
    assert member.isfile() and not member.name.startswith('/') and '..' not in Path(member.name).parts
    path=destination/member.name;payload=t.extractfile(member).read()
    if path.exists():assert path.read_bytes()==payload,'conflicting saved profile bytes'
    else:path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(payload)
 case_info=json.loads((root/'g64-evidence/cases'/(label+'-summary.json')).read_text())['case']
 interleave=int(case_info.get('interleave',0))
 def logical(rank):
  return (rank%8)*8+rank//8 if interleave==1 else rank
 expected_dir=root/'g64-evidence/cases'/(label+'-expected')
 models={};schedules={}
 for p in (root/'g64-evidence/cases'/label).glob('rank*.log'):
  rank=int(re.search(r'rank(\d+)',p.name).group(1));text=p.read_text(errors='replace')
  for line in text.splitlines():
   if line.startswith('CLOCK_MODEL '):models[rank]={k:float(v) for k,v in re.findall(r'(\w+)=([-+\d.eE]+)',line)}
   if line.startswith('CLOCK_SCHEDULE '):schedules[rank]={k:int(v) for k,v in re.findall(r'(\w+)=(\d+)',line)}
 def ref(rank,cycle):
  if rank not in models:return None
  m=models[rank];return m['anchor']+m['offset']+(cycle-m['anchor'])*(1+m['rate'])
 for ordinal in range(4):
  expected=json.loads((expected_dir/(str(ordinal)+'.json')).read_text());capture=expected['capture_id'];cap=destination/'profile'/capture
  records=[cap/('rank-%d.records.bin'%rank) for rank in range(64)]
  assert all(p.is_file() for p in records),'missing rank records'
  shards=[]
  for rank in range(64):
   choices=list(cap.glob('rank-%d.records.bin.manifest-*.json'%rank));assert choices,'missing producer shard'
   path=max(choices,key=lambda p:int(re.search(r'manifest-(\d+)\.json$',p.name).group(1)))
   shards.append(path)
  report=cap/'report'
  if not args.get('raw_only',False):
   merged=merge_manifest_shards(expected,shards,mapping);manifest=cap/'merged-manifest.json';manifest.write_text(json.dumps(merged,separators=(',',':')))
   report=cap/'report'
   command=[sys.executable,'-m','tilexr_profiling','--mapping',str(mapping),'--manifest',str(manifest),'--output-dir',str(report),'--artifacts','perfetto','markdown','json']
   for p in records:command+=['--records',str(p)]
   for attempt in range(3):
    report=root/'g64-evidence/profile-reports'/label/(str(ordinal)+'-'+uuid.uuid4().hex[:8])
    report.parent.mkdir(parents=True,exist_ok=True)
    command[command.index('--output-dir')+1]=str(report)
    p=subprocess.run(command,env=dict(__import__('os').environ,PYTHONPATH=str(source/'tools/profiling/python')),capture_output=True,timeout=180)
    (cap/('analysis-command-'+str(attempt)+'.out')).write_bytes(p.stdout);(cap/('analysis-command-'+str(attempt)+'.err')).write_bytes(p.stderr)
    if p.returncode==0:break
    if 'WinError 5' not in p.stderr.decode(errors='replace'):break
    time.sleep(1)
   assert p.returncode==0,p.stderr.decode(errors='replace')[-1000:]
   analysis=json.loads((report/'analysis.json').read_text());prov=analysis['provenance'];comp=prov['completeness']
   assert prov['status']=='complete' and prov['health_status']=='complete',(prov['status'],prov['health_status'])
   assert comp['expected_stream_count']==3072 and comp['usable_stream_count']==3072 and comp['missing_stream_count']==0 and comp['dropped_record_count']==0
   health_state=prov['health_status']
  else:
   comp={}
   health_state='raw_complete_sdk_manifest_pending'
  files=load_record_files(records);cq_by_group_route={};cq_identities=set();kernel_ends={r:[] for r in range(64)};stages={};group_rows=[];late=[];global_points={g:{k:[] for k in ['send_first','cq_last','ready_last','sdma_last']} for g in range(4)}
  streams=[stream for f in files for stream in f.streams]
  assert len(streams)==3072 and {x.id for x in streams}=={x['stream_id'] for x in expected['participants']}
  assert all(x.complete and not x.overflow and x.dropped_count==0 for x in streams)
  if args.get('raw_only',False):
   comp={'expected_stream_count':3072,'present_stream_count':len(streams),'usable_stream_count':len(streams),'missing_stream_count':0,'dropped_record_count':0,'overflowed_stream_count':0}
  perrank={r:{g:{'send':[],'cq':[],'ready':[],'sdma':[]} for g in range(4)} for r in range(64)}
  for f in files:
   assert str(f.capture_id)==capture
   for stream in f.streams:
    rank=stream.id>>16;lane=stream.id&65535
    values={}
    for record in stream.records:
     assert record.event_id not in values,'duplicate event in one fixed invocation'
     values[record.event_id]=record.timestamp
    if 2 in values:kernel_ends[rank].append(values[2])
    for stage,base_id in [('clock_wait',1000),('send',2000),('cq',3000),('ready',4000),('copy',5000),('sdma',11000)]:
     for peer in range(64):
      begin=values.get(base_id+2*peer);end=values.get(base_id+2*peer+1)
      if begin is None or end is None:continue
      assert end>=begin
      distance=min((logical(peer)-logical(rank))%64,(logical(rank)-logical(peer))%64);assert distance>0
      if interleave==2:
       distance={2:10,10:2,6:14,14:6,3:19,19:3,5:21,21:5,4:28,28:4}.get(distance,distance)
      group=(distance-1)//8
      stages.setdefault(stage,[]).append((end-begin)/1000)
      if stage=='cq':
       route=lane//16;assert route in [0,1]
       assert (rank,peer,route) not in cq_identities
       cq_identities.add((rank,peer,route));cq_by_group_route.setdefault(str(group)+'-route'+str(route),[]).append((end-begin)/1000)
      if stage=='clock_wait' and rank in schedules:
       s=schedules[rank];target=s['base']+(ordinal+1)*s['period']+(0 if group==0 else (s.get('first_gap',0) or s['gap'])+(group-1)*s['gap']);late.append((end-target)/1000)
      if stage in ['send','cq','ready','sdma']:
       perrank[rank][group][stage].append((begin,end))
       if rank in models:
        key={'send':'send_first','cq':'cq_last','ready':'ready_last','sdma':'sdma_last'}[stage]
        global_points[group][key].append(ref(rank,begin if stage=='send' else end))
  for rank,groups in perrank.items():
   for g,values in groups.items():
    first=min(b for b,e in values['send']) if values['send'] else None
    group_rows.append({'rank':rank,'group':g,'last_cq_from_first_send_us':(max(e for b,e in values['cq'])-first)/1000 if values['cq'] and first is not None else None,'output_complete_from_first_send_us':(max(e for b,e in values['sdma'])-first)/1000 if values['sdma'] and first is not None else None})
  expected_cq={(r,p,route) for r in range(64) for p in range(64) if p!=r for route in [0,1] if route==0 or r//8!=p//8}
  assert cq_identities==expected_cq,'missing or unexpected physical peer/route CQ'
  send_spans={str(g):stats([(max(e for b,e in groups[g]['send'])-min(b for b,e in groups[g]['send']))/1000 for groups in perrank.values() if groups[g]['send']]) for g in range(4)}
  ready_tail=stats([(max(kernel_ends[r])-max(e for g in perrank[r].values() for b,e in g['ready']))/1000 for r in range(64)])
  aggregate={g:{key:(min(v) if key=='send_first' else max(v)) if v else None for key,v in points.items()} for g,points in global_points.items()}
  isolation=None
  if models:
   boundary=aggregate[1]['send_first']
   isolation={'groups':{g:{'network_us':(aggregate[g]['cq_last']-aggregate[g]['send_first'])/1000,'last_ready_from_first_send_us':(aggregate[g]['ready_last']-aggregate[g]['send_first'])/1000,'last_reclaim_from_first_send_us':(aggregate[g]['sdma_last']-aggregate[g]['send_first'])/1000} for g in range(4)},'cq_gaps_us':[(aggregate[g+1]['send_first']-aggregate[g]['cq_last'])/1000 for g in range(3)],'reclaim_gaps_us':[(aggregate[g+1]['send_first']-aggregate[g]['sdma_last'])/1000 for g in range(3)],'models':len(models)}
  row={'label':label,'capture':capture,'ordinal':ordinal,'configuration':case_info,'tool_revision':args.get('tool_revision'),'coverage':comp,'health':health_state,'stage_latency':{k:stats(v) for k,v in stages.items()},'group_send_spans':send_spans,'cq_by_group_route':{k:stats(v) for k,v in cq_by_group_route.items()},'cq_physical_route_pairs':len(cq_identities),'last_ready_to_kernel_end':ready_tail,'clock_wait_end_minus_target':stats(late),'aligned_group_isolation':isolation,'report':str(report) if not args.get('raw_only',False) else None,'group_rows':group_rows}
  (cap/('group-analysis-raw.json' if args.get('raw_only',False) else 'group-analysis.json')).write_text(json.dumps(row,indent=2));summary=dict(row);summary.pop('group_rows');summaries.append(summary)
  del files;gc.collect()
summary_path=root/'g64-evidence/profile-evidence'/('summary-raw.json' if args.get('raw_only',False) else 'summary.json')
previous=json.loads(summary_path.read_text()) if summary_path.exists() else []
updated={(row['label'],row['capture']):row for row in previous}
updated.update({(row['label'],row['capture']):row for row in summaries})
summary_path.write_text(json.dumps(list(updated.values()),indent=2));print(json.dumps(summaries))
