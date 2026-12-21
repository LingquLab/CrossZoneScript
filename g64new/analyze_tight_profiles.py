"""Persist existing ON captures, validate SDK08 completeness, then analyze spans."""
from connection import *
import base64,tarfile,io,sys,statistics,math,csv,uuid,hashlib,os,gc
sdk=evidence/'sdk';tool_revision='08a18780ee0c9453878b1f4d2a29dfaf6c3f9216'
assert subprocess.check_output(['git','-C',str(sdk),'rev-parse','HEAD'],text=True).strip()==tool_revision
sys.path.insert(0,str(sdk/'tools/profiling/python'))
from tilexr_profiling.manifest import merge_manifest_shards,mapping_fingerprint
from tilexr_profiling.records import load_record_files
mapping=evidence/'mainbc27.mapping.json';fingerprint=mapping_fingerprint(mapping)
profile_root=Path.cwd()/'gp'/config['job_id'][:8]/'t1';profile_root.mkdir(parents=True,exist_ok=True)
(evidence/'profile-location-tight.json').write_text(json.dumps(dict(root=str(profile_root),reason='short path avoids Windows MAX_PATH during original sidecar extraction'),indent=2))
all_summaries=[];inputs=[];all_rank_rows=[]
from tight_physical_analysis import analyze,transitions
def stats(v):
 s=sorted(v)
 if not s:return dict(n=0)
 def pct(p):
  a=(len(s)-1)*p;i=int(a);j=math.ceil(a);return s[i]+(s[j]-s[i])*(a-i)
 return dict(n=len(s),min=s[0],median=pct(.5),p95=pct(.95),p99=pct(.99),max=s[-1])
assert len(args['labels'])==1, 'one retained tight case per analysis phase'
for label in args['labels']:
 assert re.fullmatch('[A-Za-z0-9_.-]+',label)
 saved=json.loads((evidence/'cases'/(label+'-summary.json')).read_text());assert saved['status']=='PASS'
 case=saved['case'];assert case['send_window']==1 and case['primary_1024']==768 and case['split_copy']==0
 assert case['first_gap_us']==800 and case['gap_us']==1450 and saved['capture_schedule_iterations']==[0,1,2,3]
 binding=json.loads((evidence/(label+'-capture-binding.json')).read_text())
 assert binding['result']['library_revision']=='bc27e50b6f83de0835d829d90563520881e6eb6c'
 assert binding['result']['analyzer_revision']==tool_revision
 assert binding['result']['mapping_fingerprint']==fingerprint=='6df351b52935208dfcab00a899a8fe19847a21ed59054dd2005c392ede421476'
 assert [r['schedule_iteration'] for r in binding['result']['capture_binding']]==[0,1,2,3]
 inventory={(r['capture'],r['rank']):r for r in binding['inventory']};assert len(inventory)==256
 dest=profile_root/hashlib.sha256(label.encode()).hexdigest()[:6];dest.mkdir(exist_ok=True)
 retained=[evidence/(label+'-raw-capture-'+str(i)+'.out') for i in range(8)]
 if all(path.is_file() for path in retained):
  nodes=[dict(stdout=base64.b64encode(path.read_bytes()).decode()) for path in retained]
  assert all(b'__PROFILE_ARCHIVE__' in path.read_bytes() for path in retained)
 else:raise AssertionError('retained raw archives missing; no new collection or hardware replay')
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
  assert binding['result']['capture_binding'][ordinal]['capture']==capture
  records=[cap/('rank-'+str(rank)+'.records.bin') for rank in range(64)];assert all(p.is_file() for p in records)
  for rank,path in enumerate(records):assert hashlib.sha256(path.read_bytes()).hexdigest()==inventory[capture,rank]['sha256']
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
  assert coverage['expected_stream_count']==coverage['usable_stream_count']==3072
  assert all(coverage[key]==0 for key in ['missing_stream_count','dropped_record_count','dropped_stream_count','overflowed_stream_count','excluded_stream_count'])
  files=load_record_files(records);streams=[stream for file in files for stream in file.streams]
  assert len(streams)==3072 and {s.id for s in streams}=={p['stream_id'] for p in expected['participants']}
  assert all(s.complete and not s.overflow and s.dropped_count==0 for s in streams)
  assert all(str(file.capture_id)==capture for file in files)
  assert all(m['cyclesPerSecond']==10**9 for m in q32.values())
  physical=analyze(files,q32,schedules,ordinal,stats)
  summary=dict(label=label,ordinal=ordinal,schedule_iteration=ordinal,capture=capture,
      library_revision='bc27e50b6f83de0835d829d90563520881e6eb6c',analyzer_revision=tool_revision,
      skew_revision='683decec47eddb8f1632155e78695743b6c7fa46',mapping_fingerprint=fingerprint,
      coverage=coverage,health=provenance['health_status'],physical=physical['summary'],
      model_max_rms_cycles=max(float(m['rms']) for m in models.values()),
      model_max_rate_se=max(float(m['rate_se']) for m in models.values()),model_age_s=max(ages),report=str(report))
  full=dict(summary=summary,rank_rows=physical['rank_rows'],core_pairs=physical['core_pairs'],
      first_rows=physical['first_rows'],missing_prior=physical['missing_prior'])
  (cap/'tight-physical-analysis.json').write_text(json.dumps(full,indent=2))
  all_rank_rows+=physical['rank_rows'];all_summaries.append(summary)
  plan=[next(iter(schedules.values()))['reference_target'],ordinal,800000,1450000]
  lines=[' '.join(map(str,plan))]
  for rank in range(64):
   m=q32[rank];lines.append(' '.join(map(str,[rank,m['version'],m['localAnchor'],m['referenceAnchor'],m['rateCorrectionQ32'],m['cyclesPerSecond']])))
  for (rank,peer,route),(core,begin,end) in sorted(physical['raw_selected'].items()):lines.append(f'{rank} {core} {peer} {begin} {end}')
  input_file=cap/'skew-input.txt';input_file.write_text('\n'.join(lines)+'\n')
  inputs.append(dict(label=label,ordinal=ordinal,schedule_iteration=ordinal,capture=capture,input=str(input_file),cap=str(cap)))
  totals={rank:[0,0] for rank in range(64)}
  for metric in merged['stage_metrics']:
   if metric['stage']=='send_all' and metric.get('status','known')=='known':
    lane=metric['stream_id']&65535;rank=metric['stream_id']>>16;assert lane<32
    totals[rank][lane//16]+=metric['bytes']
  assert all(value==[822083584,234881024] for value in totals.values())
  compact={k:summary[k] for k in ['label','ordinal','schedule_iteration','capture','coverage','health','model_max_rms_cycles','model_age_s','report']}
  compact['physical']=physical['summary']
  print(json.dumps(compact),flush=True);del files,streams,physical;gc.collect()
 paired,cross=transitions(all_rank_rows,stats)
 (dest/'tight-cross-round.json').write_text(json.dumps(dict(paired=paired,summary=cross),indent=2))
 print(json.dumps(dict(label=label,cross_round_pairs=len(paired),cross_round_summary=cross,scope='All cross-round differences paired within rank before aggregation; ON only, not an OFF performance claim.')),flush=True)
(evidence/'tight-skew-input-index.json').write_text(json.dumps(inputs,indent=2))
(profile_root/'tight-summary.json').write_text(json.dumps(all_summaries,indent=2))
