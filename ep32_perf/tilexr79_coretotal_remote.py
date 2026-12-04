"""Run the fixed same-input TileXR core-total case once; keep profiler and raw results local."""
import pathlib,json,subprocess,os,shlex,hashlib,socket,datetime,time,traceback,runpy
REV='b0406146962cdc8c4cf4dea23f2d35d471a40b20'
R=pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-'+REV[:12]+'-host79-v1')
b=json.loads((R/'build-result.json').read_text());c=json.loads((R/'capture-state.json').read_text())
assert b['status']=='BUILT_NO_DEVICE' and b['revision']==REV and c['status']=='CAPTURE_PASS_DEEPEP_CORRECT'
EXPECTED='53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9'
source=pathlib.Path(b['operator_source']);logical=runpy.run_path(str(source/'tests/hardware/logical_inputs.py'))['verify'];assert logical(R/'logical-inputs')['logical_sha256']==EXPECTED
D=R/'core-total';D.mkdir(exist_ok=False);state=D/'state.json';s={'status':'PREPARING','revision':REV,'reference_revision':b['reference_revision'],'runtime_revision':b['runtime_revision'],'logical_sha256':EXPECTED,'root':str(R),'output':str(D/'output'),'mode':'core-total','warmup':10,'measured':50,'device_launch':False,'formal_task_duration':None}
def save():state.write_text(json.dumps(s,indent=2))
def idle(name):
 P=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-481dfd1d0e2b-host79-v1');p=subprocess.run(['/usr/bin/python3',str(P/'check_npu_status.py'),str(P/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(D/(name+'.json')).write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Occupancy unknown or busy'
save()
try:
 for artifact in b['artifacts']:assert hashlib.sha256(pathlib.Path(artifact['path']).read_bytes()).hexdigest()==artifact['sha256'],'Artifact changed'
 env=json.loads((R/'environment.json').read_text())
 for key in ['RANK','WORLD_SIZE','LOCAL_RANK','ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID','LD_PRELOAD']:env.pop(key,None)
 idle('pre-idle');sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close();assert port<65400
 # The controller and reference worker retain all original round/barrier boundaries.
 command=['/usr/bin/python3',str(source/'tests/hardware/run_dispatch_ep16.py'),'--build',b['build'],'--case-dir',str(R/'logical-inputs'),'--logical-input-dir',str(R/'logical-inputs'),'--output',str(D/'output'),'--port',str(port),'--bs','32','--profile-mode','core-total','--warmup','10','--measured','50']
 profiler=b['profiler'];assert profiler['help_exit']==0
 argv=[profiler['path'],'--application='+shlex.join(command),'--output='+str(D/'msprof'),'--task-time=on','--runtime-api=on']
 (D/'command.json').write_text(json.dumps({'argv':argv,'worker_controller':command,'profiling_scope':'msprof application controller with 16 spawned workers; actual collected task coverage must be checked'},indent=2))
 s.update(status='RUNNING',device_launch=True,started_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat());save();begin=time.monotonic()
 with (D/'process.stdout').open('wb') as out,(D/'process.stderr').open('wb') as err:
  p=subprocess.run(['bash','--noprofile','--norc','-c','ulimit -Sn 65536\nexec '+shlex.join(['timeout','--signal=TERM','--kill-after=30s','600s',*argv])],env=env,cwd=D,stdout=out,stderr=err,timeout=640)
 s.update(exit=p.returncode,wall_seconds=time.monotonic()-begin);save();idle('post-idle');s['post_idle']=True;save();assert p.returncode==0,'TileXR or profiler stopped; inspect logs before retry'
 summary=json.loads((D/'output/summary.json').read_text());assert summary['passed'] and summary['logical_sha256']==EXPECTED and summary['measured']==50
 assert logical(R/'logical-inputs')['logical_sha256']==EXPECTED
 (D/'analyze.py').write_text(ANALYZER_SOURCE);analysis=runpy.run_path(str(D/'analyze.py'))['analyze'](D/'output',10,50,'core-total')
 files=[str(x.relative_to(D)) for x in (D/'msprof').rglob('*.csv')];(D/'profiler-files.json').write_text(json.dumps(files,indent=2))
 s.update(status='TILEXR_CORE_TOTAL_CORRECT',ranks=16,same_core_records=analysis['same_core_records'],per_group_stage=analysis['per_group_stage'],profiler_csv_files=files[:15],profiler_csv_count=len(files),formal_task_duration_status='not extracted; coverage and kernel identity require saved-artifact analysis',limits=analysis['limits']);save()
except Exception as e:
 s.update(status='STOPPED',error=type(e).__name__+': '+str(e)[:300]);(D/'error.txt').write_text(traceback.format_exc());s['stderr_tail']=(D/'process.stderr').read_text(errors='replace')[-650:] if (D/'process.stderr').exists() else '';save()
brief=dict(s);brief['logs']=str(D);text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<3900;print(text)
if s['status']!='TILEXR_CORE_TOTAL_CORRECT':raise SystemExit(1)
