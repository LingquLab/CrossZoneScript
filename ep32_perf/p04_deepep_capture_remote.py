"""Run exactly one fixed P0-4 mode, preserve raw profiler/epoch/admission evidence, never replay."""
import datetime,hashlib,json,math,os,pathlib,re,runpy,shlex,socket,statistics,subprocess,time,traceback
REV='e7ce3dfa60e3684a58d559e00a235fd7433e68f2';R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-'+REV[:12]+'-host79-v1')
assert MODE in ['normal','pre-ready'];assert json.loads(pathlib.Path('/root/deepep-build-validation/p04-e7ce3df-08449b9-builds-host79-v1/state.json').read_text())['status']=='BOTH_BUILT_NO_DISPATCH'
b=json.loads((R/'build-result.json').read_text());assert b['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED' and b['revision']==REV and b['ep16_preready_diagnostic'] is True and b['reference_profile_enabled'] is False
assert b['wheel_sha256']=='8357ec581530c96b9b1fc564086fa45f0534401c20489da89478dc04181d6469'
if MODE=='pre-ready':
 prior=json.loads((R/'P04-normal/state.json').read_text());assert prior['status']=='P04_MODE_PASS' and prior['post_idle'] is True,'normal control must pass before pre-ready'
D=R/('P04-'+MODE);assert not D.exists(),'Existing P0-4 mode state; inspect instead of replay'
owned=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  command=(p/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  if str(R) in command and 'test_ep16_preready_diagnostic.py' in command:owned.append(int(p.name))
 except OSError:pass
assert not owned,'Existing P0-4 owned process: '+str(owned)
D.mkdir();state=D/'state.json';s=dict(status='PREPARING',revision=REV,production_base='586caf8b9489ecf016ad2ac47fca6abad120d7a4',mode=MODE,root=str(R),output=str(D/'output'),device_launch=False,diagnostic_only=True,product_performance=False,boundary_guard='not_instrumented',wheel_sha256=b['wheel_sha256'],concurrent_build=False)
def save():state.write_text(json.dumps(s,indent=2))
def idle(name):
 p=subprocess.run(['/usr/bin/python3',str(R/'check_npu_status.py'),str(R/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(D/(name+'.json')).write_text(p.stdout)
 assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Occupancy busy or unknown: '+name
save()
try:
 assert hashlib.sha256(pathlib.Path(b['wheel']).read_bytes()).hexdigest()==b['wheel_sha256']
 source=R/'source';assert subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()==REV
 assert not subprocess.check_output(['git','-C',str(source),'diff','HEAD','--name-only'],text=True)
 dataset=pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-b0406146962c-host79-v1/logical-inputs')
 verify=runpy.run_path(str(source/'tests/elastic/preready/logical_inputs.py'))['verify'];manifest=verify(dataset);assert manifest['logical_sha256']=='53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9'
 s['logical_sha256']=manifest['logical_sha256'];save()
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
 for k in ['RANK','WORLD_SIZE','LOCAL_RANK','LOCAL_WORLD_SIZE','ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID','DEEPEP_LL_INIT_TRACE','DEEPEP_EP16_RECEIVER_DIAGNOSTIC','LD_PRELOAD']:env.pop(k,None)
 cache=R/('jit-P04-'+MODE);cache.mkdir(exist_ok=False);env.update(EP_JIT_CACHE_DIR=str(cache),PYTHONPATH=str(R),PYTHONFAULTHANDLER='1',PYTHONUNBUFFERED='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',DEEPEP_LL_REFERENCE_PROFILE='OFF',DEEPEP_LL_RUN_REVISION=REV,ASCEND_PROF_SK_ON='0',ASCEND_LAUNCH_BLOCKING='0',debug_op_exec_trace='0')
 affinity=sorted(os.sched_getaffinity(0));assert len(affinity)>=24;os.sched_setaffinity(0,affinity[:-4]);s['cpu_affinity']=affinity[:-4];s['jit_cache']=str(cache);save()
 idle('pre-idle')
 mapping=subprocess.run(['npu-smi','info','-m'],capture_output=True,text=True,timeout=20);(D/'mapping.txt').write_text(mapping.stdout);ids=[int(x.split()[0]) for x in mapping.stdout.splitlines() if len(x.split())>=5 and all(z.isdigit() for z in x.split()[:4])];assert mapping.returncode==0 and sorted(ids)==list(range(16))
 sockets=[]
 for _ in range(2):
  sock=socket.socket();sock.bind(('0.0.0.0',0));sockets.append((sock,sock.getsockname()[1]))
 master,shmem=[v for _,v in sockets]
 for sock,_ in sockets:sock.close()
 args=[b['python'],str(source/'tests/elastic/test_ep16_preready_diagnostic.py'),'--mode',MODE,'--preready-manifest',str(dataset),'--backend','rdma','--group-backend','tcpstore','--num-processes','16','--num-nodes','1','--node-rank','0','--master-addr','90.90.93.79','--master-port',str(master),'--shmem-ip-port','tcp://90.90.93.79:'+str(shmem),'--num-tokens','32','--num-max-tokens-per-rank','256','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--route','normal','--seed','0','--do-cpu-sync','0','--dispatch-only','--skip-perf-test','--warmup','0','--num-iters','3','--perf-tail','3','--output-dir',str(D),'--run-name','output']
 s.update(status='RUNNING',device_launch=True,command=shlex.join(args),started_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat());save();begin=time.monotonic()
 with (D/'process.stdout').open('wb') as out,(D/'process.stderr').open('wb') as err:
  p=subprocess.run(['bash','--noprofile','--norc','-c','ulimit -Sn 65536\nexec '+shlex.join(['timeout','--signal=TERM','--kill-after=30s','1200s',*args])],cwd=R,env=env,stdout=out,stderr=err,timeout=1240)
 s.update(exit=p.returncode,wall_seconds=time.monotonic()-begin);save();idle('post-idle');s['post_idle']=True;save();assert p.returncode==0,'P0-4 mode process failed; stop without replay'
 report=json.loads((D/'output/summary.json').read_text());assert report['status']=='completed' and report['world_size']==16 and report['mode']==MODE and report['product_performance'] is False
 assert report['config']['warmup']==0 and report['config']['num_iters']==3
 assert len(report['results'])==1;case=report['results'][0];assert case['correctness']=='passed' and case['mode']==MODE and case['product_performance'] is False and case['logical_sha256']==manifest['logical_sha256']
 assert 'dispatch' not in case or case['dispatch'] is None,'No ordinary perf result may appear'
 comparison=case['comparison'];assert comparison['mode']==MODE and comparison['product_performance'] is False and comparison['perf_enabled'] is False and comparison['independent_rounds']==3 and comparison['per_iteration_host_collective'] is True
 rows=case['rounds'];assert len(rows)==3;durations=[];per_rank=[[] for _ in range(16)];host=[];round_summaries=[]
 for iteration,row in enumerate(rows):
  assert row['round']==iteration and row['mode']==MODE and len(row['admissions'])==len(row['ranks'])==16
  admitted=row['admissions'];assert sorted(x['rank'] for x in admitted)==list(range(16));assert len({(x['bank'],x['epoch'],x['mode'],x['logical_sha256']) for x in admitted})==1
  slots=0
  for rank,(admission,observed) in enumerate(zip(admitted,row['ranks'])):
   assert admission['rank']==rank and admission['mode']==MODE and admission['logical_sha256']==manifest['logical_sha256']
   assert observed['state']['bank']==admission['bank'] and observed['state']['epoch']==admission['epoch']
   assert admission['bytes']==admission['admission_readback_bytes']==(admission['slots']*4096 if MODE=='pre-ready' else 0)
   value=observed['kernel_us'];assert math.isfinite(value) and value>0;durations.append(value);per_rank[rank].append(value);host.append(admission['prefill_host_seconds']);slots+=admission['slots']
  round_summaries.append(dict(round=iteration,bank=admitted[0]['bank'],epoch=admitted[0]['epoch'],slots=slots,task_duration_mean_us=statistics.mean(x['kernel_us'] for x in row['ranks']),host_prepare_mean_seconds=statistics.mean(x['prefill_host_seconds'] for x in admitted)))
 assert len(durations)==48 and len(list((D/'output'/MODE).glob('round_*/rank_*/diagnostic.json')))==48
 assert verify(dataset)['logical_sha256']==manifest['logical_sha256']
 def pct(values,p):
  ordered=sorted(values);at=(len(ordered)-1)*p;i=int(at);return ordered[i]+(ordered[min(i+1,len(ordered)-1)]-ordered[i])*(at-i)
 summary=dict(samples=48,mean_us=statistics.mean(durations),p50_us=pct(durations,.5),p99_us=pct(durations,.99),min_us=min(durations),max_us=max(durations),slowest_rank_mean_us=max(statistics.mean(x) for x in per_rank))
 s.update(status='P04_MODE_PASS',correctness='passed',rounds=round_summaries,statistics=summary,host_prepare_seconds=dict(mean=statistics.mean(host),max=max(host)),rank_count=16,task_duration_samples=48,boundary_guard='not_instrumented',metadata_evidence=str(D/'output'),limits='586 diagnostic, not19 profile or product performance. Three independent rounds with a mode-specific initially empty JIT cache; first launch may be cold; per-round Host admission, different output ABI from TileXR. Normal has no packet H2D/D2H; cache heat not matched. Physical recv prefix/suffix guard not instrumented. Task durations are from torch_npu profiler; no clock graph or stable throughput claim.');save()
except Exception as error:
 s.update(status='STOPPED',error=type(error).__name__+': '+str(error)[:350]);(D/'error.txt').write_text(traceback.format_exc())
 lines=[]
 for name in ['process.stderr','process.stdout']:
  path=D/name
  if path.exists():lines+=path.read_text(errors='replace').splitlines()
 s['first_errors']=[line[:300] for line in lines if re.search(r'RuntimeError:|AssertionError:|ValueError:|error:|Error:',line)][:3];save()
brief={k:v for k,v in s.items() if k not in ['command','cpu_affinity']};print(json.dumps(brief,separators=(',',':')))
if s['status']!='P04_MODE_PASS':raise SystemExit(1)
