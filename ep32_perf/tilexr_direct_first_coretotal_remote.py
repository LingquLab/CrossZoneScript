"""Run the fixed same-input TileXR core-total case once; keep profiler and raw results local."""
import pathlib,json,subprocess,os,shlex,hashlib,socket,datetime,time,traceback,runpy
REV='76f1b450b7c7d171a81aca459351a40b4c6f1650'
R=pathlib.Path('/root/tilexr-build-validation/ep16-direct-first-deepep-input-76f1b450b7c7-host79-v2')
b=json.loads((R/'build-result.json').read_text())
assert b['status']=='BUILT_NO_DEVICE' and b['revision']==REV
EXPECTED='53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9'
source=pathlib.Path(b['operator_source']);logical=runpy.run_path(str(source/'tests/hardware/logical_inputs.py'))['verify'];assert logical(R/'logical-inputs')['logical_sha256']==EXPECTED
D=R/'core-total';D.mkdir(exist_ok=False);state=D/'state.json';s={'status':'PREPARING','revision':REV,'reference_revision':b['reference_revision'],'runtime_revision':b['runtime_revision'],'logical_sha256':EXPECTED,'root':str(R),'output':str(D/'output'),'mode':'core-total','warmup':10,'measured':50,'native_revision':b['native_revision'],'adapt_revision':REV,'kernel_source_sha256':b['kernel_source_sha256'],'runtime_library_sha256':b['runtime_library_sha256'],'device_launch':False,'formal_task_duration':None}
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

# Read saved profiler artifacts only after the one authorized launch completed.
import contextlib,io
with contextlib.redirect_stdout(io.StringIO()):
 exec(TASKSTATS_SOURCE,globals())
assert r['pooled']['samples']==800 and r['task_time_op_summary_agree'] is True
pack=[]
for rank in range(16):
 rows=[json.loads(line) for line in (D/'output'/('rank'+str(rank))/'rounds.jsonl').read_text().splitlines()]
 assert len(rows)==60 and all(x['verified'] and x['logical_input'] for x in rows)
 values={int(x['host_pack_all_rounds_ns']) for x in rows};assert len(values)==1
 pack.append(dict(rank=rank,all_rounds_ns=values.pop(),verified_rounds=60))
s.update(formal_task_duration=r['pooled'],slowest_rank_mean_us=r['slowest_device_mean_us'],task_time_op_summary_agree=True,task_stream_identity_checked=True,task_duration_evidence=str(D/'task-duration-summary.json'),rank_correctness=pack,host_repack_all_rounds_ns=dict(mean=statistics.mean(x['all_rounds_ns'] for x in pack),max=max(x['all_rounds_ns'] for x in pack)),measurement_limits='TileXR msprof task duration with core-total instrumentation and in-kernel AIV sync; separate RoundBarrier excluded. Original4096B output ABI, verified effective Hidden/Scales/weights/identity. Host repack outside kernel timing, independent per-round input snapshots. No clock calibration; not DeepEP aligned graph or matched profiling overhead.')
save()
brief={k:v for k,v in s.items() if k not in ['per_group_stage','profiler_csv_files','rank_correctness']}
print(json.dumps(brief,separators=(',',':')))
