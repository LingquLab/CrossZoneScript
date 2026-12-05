"""Run the fixed same-input TileXR full-stage diagnostic once; keep profiler and raw results local."""
import pathlib,json,subprocess,os,shlex,hashlib,socket,datetime,time,traceback,runpy
REV='76f1b450b7c7d171a81aca459351a40b4c6f1650'
R=pathlib.Path('/root/tilexr-build-validation/ep16-direct-first-deepep-input-76f1b450b7c7-host79-v2')
b=json.loads((R/'build-result.json').read_text())
assert b['status']=='BUILT_NO_DEVICE' and b['revision']==REV
EXPECTED='53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9'
source=pathlib.Path(b['operator_source']);logical=runpy.run_path(str(source/'tests/hardware/logical_inputs.py'))['verify'];assert logical(R/'logical-inputs')['logical_sha256']==EXPECTED
assert json.loads((R/'core-total/state.json').read_text())['status']=='TILEXR_CORE_TOTAL_CORRECT'
D=R/'full-stage';D.mkdir(exist_ok=False);state=D/'state.json';s={'status':'PREPARING','revision':REV,'reference_revision':b['reference_revision'],'runtime_revision':b['runtime_revision'],'logical_sha256':EXPECTED,'root':str(R),'output':str(D/'output'),'mode':'full','warmup':10,'measured':3,'native_revision':b['native_revision'],'adapt_revision':REV,'kernel_source_sha256':b['kernel_source_sha256'],'runtime_library_sha256':b['runtime_library_sha256'],'device_launch':False,'formal_task_duration':None}
def save():state.write_text(json.dumps(s,indent=2))
def idle(name):
 P=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-481dfd1d0e2b-host79-v1');p=subprocess.run(['/usr/bin/python3',str(P/'check_npu_status.py'),str(P/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(D/(name+'.json')).write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Occupancy unknown or busy'
save()
try:
 for artifact in b['artifacts']:assert hashlib.sha256(pathlib.Path(artifact['path']).read_bytes()).hexdigest()==artifact['sha256'],'Artifact changed'
 env=json.loads((R/'environment.json').read_text())
 for key in ['RANK','WORLD_SIZE','LOCAL_RANK','ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID','LD_PRELOAD']:env.pop(key,None)
 conflicts=[]
 for proc in pathlib.Path('/proc').iterdir():
  if not proc.name.isdigit():continue
  try:
   parts=(proc/'cmdline').read_bytes().split(b'\0');exe=pathlib.Path(parts[0].decode(errors='replace')).name if parts else '';cmd=b' '.join(parts).decode(errors='replace')
   if exe in ['bisheng','ccec','cmake','ninja','make'] or ('setup.py' in cmd and 'bdist_wheel' in cmd):conflicts.append(int(proc.name))
  except OSError:pass
 assert not conflicts,'Concurrent build present: '+str(conflicts)
 idle('pre-idle');sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close();assert port<65400
 # The controller and reference worker retain all original round/barrier boundaries.
 command=['/usr/bin/python3',str(source/'tests/hardware/run_dispatch_ep16.py'),'--build',b['build'],'--case-dir',str(R/'logical-inputs'),'--logical-input-dir',str(R/'logical-inputs'),'--output',str(D/'output'),'--port',str(port),'--bs','32','--profile-mode','full','--warmup','10','--measured','3']
 argv=command
 (D/'command.json').write_text(json.dumps({'argv':argv,'profiling_scope':'reference full events; no msprof; separate from core-total'},indent=2))
 s.update(status='RUNNING',device_launch=True,started_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat());save();begin=time.monotonic()
 with (D/'process.stdout').open('wb') as out,(D/'process.stderr').open('wb') as err:
  p=subprocess.run(['bash','--noprofile','--norc','-c','ulimit -Sn 65536\nexec '+shlex.join(['timeout','--signal=TERM','--kill-after=30s','600s',*argv])],env=env,cwd=D,stdout=out,stderr=err,timeout=640)
 s.update(exit=p.returncode,wall_seconds=time.monotonic()-begin);save();idle('post-idle');s['post_idle']=True;save();assert p.returncode==0,'TileXR or profiler stopped; inspect logs before retry'
 summary=json.loads((D/'output/summary.json').read_text());assert summary['passed'] and summary['logical_sha256']==EXPECTED and summary['measured']==3
 assert logical(R/'logical-inputs')['logical_sha256']==EXPECTED
 (D/'analyze.py').write_text(ANALYZER_SOURCE);analysis=runpy.run_path(str(D/'analyze.py'))['analyze'](D/'output',10,3,'full')
 # Inventory existing task CSV schemas without guessing kernel identity or timing columns.
 import csv,collections
 inventory=[]
 for pattern in ['task_time_*.csv','op_summary_*.csv']:
  paths=sorted((R/'core-total/msprof').rglob(pattern))
  first=[];headers=[];names=collections.Counter()
  for path in paths:
   with path.open(newline='') as f:
    reader=csv.DictReader(f);headers=reader.fieldnames
    for row in reader:
     name=next((v for k,v in row.items() if k and ('op name' in k.lower() or 'task name' in k.lower())),None)
     if name:names[name]+=1
     if len(first)<2:first.append(row)
  inventory.append({'pattern':pattern,'files':len(paths),'columns':headers,'name_counts':names.most_common(6),'sample_rows':first})
 (D/'existing-profiler-inventory.json').write_text(json.dumps(inventory,indent=2))
 s.update(status='TILEXR_FULL_STAGE_CORRECT',ranks=16,same_core_records=analysis['same_core_records'],phase_summary=str(D/'output/same-core-summary.json'),top_phase_envelopes=sorted([x for x in analysis['per_group_stage'] if x['stage']!='core_total'],key=lambda x:x['mean_ticks'],reverse=True)[:8],profiler_inventory=str(D/'existing-profiler-inventory.json'),limits=analysis['limits']);save()

except Exception as e:
 s.update(status='STOPPED',error=type(e).__name__+': '+str(e)[:300]);(D/'error.txt').write_text(traceback.format_exc());s['stderr_tail']=(D/'process.stderr').read_text(errors='replace')[-650:] if (D/'process.stderr').exists() else '';save()
brief=dict(s);brief['logs']=str(D);text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<3900;print(text)
if s['status']!='TILEXR_FULL_STAGE_CORRECT':raise SystemExit(1)
