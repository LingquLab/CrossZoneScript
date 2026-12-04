"""Run exactly one fixed P0-4 mode, preserve raw profiler/epoch/admission evidence, never replay."""
import datetime,hashlib,json,math,os,pathlib,re,runpy,shlex,socket,statistics,subprocess,time,traceback
REV='e7ce3dfa60e3684a58d559e00a235fd7433e68f2';RUNNER_REV='0974310bfe7c7efe6de655fd372d839fe54fec27';BASE_ROOT=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-'+REV[:12]+'-host79-v1');R=BASE_ROOT/'P04-v3-0974310bfe7c-argvfix-v1'
for old_mode in ['normal','pre-ready']:
 old=json.loads((BASE_ROOT/('P04-'+old_mode)/'state.json').read_text());assert old['status']=='P04_MODE_PASS' and old['post_idle'] is True
assert (BASE_ROOT/'P04-normal/saved-trace-evidence.json').exists(),'Wait for submitted read-only v1 trace query before new sampling'
assert MODE=='normal';assert json.loads(pathlib.Path('/root/deepep-build-validation/p04-e7ce3df-08449b9-builds-host79-v1/state.json').read_text())['status']=='BOTH_BUILT_NO_DISPATCH'
b=json.loads((BASE_ROOT/'build-result.json').read_text());assert b['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED' and b['revision']==REV and b['ep16_preready_diagnostic'] is True and b['reference_profile_enabled'] is False
assert b['wheel_sha256']=='8357ec581530c96b9b1fc564086fa45f0534401c20489da89478dc04181d6469'
if MODE=='pre-ready':
 prior=json.loads((R/'P04-normal/state.json').read_text());assert prior['status']=='P04_MODE_PASS' and prior['post_idle'] is True,'normal control must pass before pre-ready'
old_dir=BASE_ROOT/'P04-v3-0974310bfe7c'/'P04-normal'
old_state=json.loads((old_dir/'state.json').read_text())
assert old_state['status']=='STOPPED' and old_state['exit']==1 and old_state['post_idle'] is True
assert not list((old_dir/'output').glob('normal/round_*/rank_*/samples.json')),'Unexpected samples in old failed attempt; inspect before launch'
R.mkdir(exist_ok=True)
D=R/('P04-'+MODE);assert not D.exists(),'Existing P0-4 mode state; inspect instead of replay'
owned=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  command=(p/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  if str(R) in command and 'test_ep16_preready_diagnostic.py' in command:owned.append(int(p.name))
 except OSError:pass
assert not owned,'Existing P0-4 owned process: '+str(owned)
D.mkdir();state=D/'state.json';s=dict(status='PREPARING',revision=REV,runner_revision=RUNNER_REV,sampling_protocol='two-warmups-three-single-call-ST-clock-measurements/v3',production_base='586caf8b9489ecf016ad2ac47fca6abad120d7a4',mode=MODE,root=str(R),output=str(D/'output'),process_started=False,dispatch_task_count=None,diagnostic_only=True,product_performance=False,boundary_guard='not_instrumented',wheel_sha256=b['wheel_sha256'],concurrent_build=False)
def save():state.write_text(json.dumps(s,indent=2))
def no_competing_work():
 conflicts=[]
 for proc in pathlib.Path('/proc').iterdir():
  if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
  try:
   args=(proc/'cmdline').read_bytes().split(b'\0');exe=pathlib.Path(args[0].decode(errors='replace')).name if args else ''
   cmd=b' '.join(args).decode(errors='replace')
   if exe in ['bisheng','ccec','ninja','cmake','make'] or ('setup.py' in cmd and any(x in cmd for x in ['build','bdist_wheel'])) or ('test_ep16_preready_diagnostic.py' in cmd and ('python' in exe or exe=='timeout')):
    conflicts.append(int(proc.name))
  except (OSError,IndexError):pass
 assert not conflicts,'Competing build/diagnostic process present: '+str(conflicts)
def idle(name):
 p=subprocess.run(['/usr/bin/python3',str(BASE_ROOT/'check_npu_status.py'),str(BASE_ROOT/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(D/(name+'.json')).write_text(p.stdout)
 assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Occupancy busy or unknown: '+name
save()
try:
 assert hashlib.sha256(pathlib.Path(b['wheel']).read_bytes()).hexdigest()==b['wheel_sha256']
 source=R/'source'
 if not source.exists():
  bundle=R/'runner-v3.bundle';bundle.write_bytes(RUNNER_BUNDLE);assert hashlib.sha256(bundle.read_bytes()).hexdigest()==RUNNER_BUNDLE_SHA
  with (R/'source-prepare.log').open('wb') as log:
   for command in [['git','clone','--no-hardlinks','--no-checkout',str(BASE_ROOT/'source'),str(source)],['git','-C',str(source),'fetch',str(bundle),'HEAD'],['git','-C',str(source),'checkout','--detach',RUNNER_REV]]:
    subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=120)
 assert subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()==RUNNER_REV
 assert subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD^'],text=True).strip()=='76048ce336f8af54e7048925bd4aa69afd0aaaa5'
 assert not subprocess.check_output(['git','-C',str(source),'diff','HEAD','--name-only'],text=True)
 changed=set(subprocess.check_output(['git','-C',str(source),'diff','--name-only',REV,RUNNER_REV],text=True).splitlines());assert changed=={'docs/experiments/ep16-preready-diagnostic.md','tests/elastic/test_ep16_preready_diagnostic.py','tests/elastic/test_ubx_ep16_preready.py'},'Runner v3 must not change native/kernel'
 s['runner_source']=str(source);s['runner_bundle_sha256']=RUNNER_BUNDLE_SHA;save()
 dataset=pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-b0406146962c-host79-v1/logical-inputs')
 verify=runpy.run_path(str(source/'tests/elastic/preready/logical_inputs.py'))['verify'];manifest=verify(dataset);assert manifest['logical_sha256']=='53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9'
 s['logical_sha256']=manifest['logical_sha256'];save()
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(BASE_ROOT/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
 for k in ['RANK','WORLD_SIZE','LOCAL_RANK','LOCAL_WORLD_SIZE','ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID','DEEPEP_LL_INIT_TRACE','DEEPEP_EP16_RECEIVER_DIAGNOSTIC','LD_PRELOAD']:env.pop(k,None)
 cache=R/('jit-P04-'+MODE);cache.mkdir(exist_ok=False);env.update(EP_JIT_CACHE_DIR=str(cache),PYTHONPATH=str(R),PYTHONFAULTHANDLER='1',PYTHONUNBUFFERED='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',DEEPEP_LL_REFERENCE_PROFILE='OFF',DEEPEP_LL_RUN_REVISION=REV,ASCEND_PROF_SK_ON='0',ASCEND_LAUNCH_BLOCKING='0',debug_op_exec_trace='0')
 affinity=sorted(os.sched_getaffinity(0));assert len(affinity)>=24;os.sched_setaffinity(0,affinity[:-4]);s['cpu_affinity']=affinity[:-4];s['jit_cache']=str(cache);save()
 no_competing_work()
 idle('pre-idle')
 mapping=subprocess.run(['npu-smi','info','-m'],capture_output=True,text=True,timeout=20);(D/'mapping.txt').write_text(mapping.stdout);ids=[int(x.split()[0]) for x in mapping.stdout.splitlines() if len(x.split())>=5 and all(z.isdigit() for z in x.split()[:4])];assert mapping.returncode==0 and sorted(ids)==list(range(16))
 sockets=[]
 for _ in range(2):
  sock=socket.socket();sock.bind(('0.0.0.0',0));sockets.append((sock,sock.getsockname()[1]))
 master,shmem=[v for _,v in sockets]
 for sock,_ in sockets:sock.close()
 args=[b['python'],str(source/'tests/elastic/test_ep16_preready_diagnostic.py'),'--mode',MODE,'--preready-manifest',str(dataset),'--backend','rdma','--group-backend','tcpstore','--num-processes','16','--num-nodes','1','--node-rank','0','--master-addr','90.90.93.79','--master-port',str(master),'--shmem-ip-port','tcp://90.90.93.79:'+str(shmem),'--num-tokens','32','--num-max-tokens-per-rank','256','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--route','normal','--seed','0','--do-cpu-sync','0','--dispatch-only','--clock-align','--clock-align-mode','stream','--clock-align-calibration-windows','4','--clock-align-calibration-gap-secs','20','--clock-align-samples','64','--clock-align-lead-us','2000000','--warmup','2','--num-iters','3','--perf-tail','3','--output-dir',str(D),'--run-name','output']
 validation_code='import argparse,json,runpy,sys; own=argparse.ArgumentParser(); own.add_argument("--mode",choices=("normal","pre-ready"),required=True); own.add_argument("--preready-manifest",required=True); extra,remaining=own.parse_known_args(json.loads(sys.argv[2])); helpers=runpy.run_path(sys.argv[1]); a=helpers["parse_args"](remaining); a.do_cpu_sync=0; a.do_handle_copy=0; m=helpers["validate_args"](a,16); assert m==256 and a.clock_align and a.clock_align_mode=="stream" and not a.skip_perf_test and not a.ll_reference_profile; print(json.dumps(dict(status="CPU_ARGV_PASS",capacity=m,mode=extra.mode,clock_align_mode=a.clock_align_mode,bootstrap=False)))'
 validation=subprocess.run([b['python'],'-c',validation_code,str(source/'tests/elastic/test_ep_low_latency.py'),json.dumps(args[2:])],cwd=R,env=env,capture_output=True,text=True,timeout=30)
 (D/'cpu-argv-validation.stdout').write_text(validation.stdout);(D/'cpu-argv-validation.stderr').write_text(validation.stderr)
 assert validation.returncode==0,'CPU actual parse_args/validate_args failed; no worker start'
 s['cpu_argv_validation']=json.loads(validation.stdout.splitlines()[-1]);save()
 no_competing_work()
 idle('pre-launch-idle')
 s.update(status='RUNNING',process_started=True,command=shlex.join(args),started_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat());save();begin=time.monotonic()
 with (D/'process.stdout').open('wb') as out,(D/'process.stderr').open('wb') as err:
  p=subprocess.run(['bash','--noprofile','--norc','-c','ulimit -Sn 65536\nexec '+shlex.join(['timeout','--signal=TERM','--kill-after=30s','1200s',*args])],cwd=R,env=env,stdout=out,stderr=err,timeout=1240)
 s.update(exit=p.returncode,wall_seconds=time.monotonic()-begin);save();idle('post-idle');s['post_idle']=True;save();assert p.returncode==0,'P0-4 mode process failed; stop without replay'
 report=json.loads((D/'output/summary.json').read_text());assert report['status']=='completed' and report['world_size']==16 and report['mode']==MODE and report['product_performance'] is False
 assert report['config']['warmup']==2 and report['config']['num_iters']==3
 assert len(report['results'])==1;case=report['results'][0];assert case['correctness']=='passed' and case['mode']==MODE and case['product_performance'] is False and case['logical_sha256']==manifest['logical_sha256']
 assert 'dispatch' not in case or case['dispatch'] is None,'No ordinary perf result may appear'
 comparison=case['comparison'];assert comparison['diagnostic']=='ep16-payload-preready/v3' and comparison['warmup']==2 and comparison['sampling_protocol']=='two-warmups-three-single-call-ST-clock-measurements/v3' and comparison['mode']==MODE and comparison['product_performance'] is False and comparison['perf_enabled'] is False and comparison['independent_rounds']==3 and comparison['per_iteration_host_collective'] is True
 warmups=case['warmup_rounds'];rows=case['rounds'];assert len(warmups)==2 and len(rows)==3;durations=[];per_rank=[[] for _ in range(16)];host=[];round_summaries=[];warmup_summaries=[];clock_rows=[]
 for iteration,row in enumerate(warmups+rows):
  sampled=iteration>=2
  assert row['round']==iteration and row['sampled'] is sampled and row['diagnostic']=='ep16-payload-preready/v3' and row['mode']==MODE and len(row['admissions'])==len(row['ranks'])==16
  admitted=row['admissions'];assert sorted(x['rank'] for x in admitted)==list(range(16));assert len({(x['bank'],x['epoch'],x['mode'],x['logical_sha256']) for x in admitted})==1
  slots=0
  for rank,(admission,observed) in enumerate(zip(admitted,row['ranks'])):
   assert admission['rank']==rank and admission['mode']==MODE and admission['logical_sha256']==manifest['logical_sha256']
   assert observed['state']['bank']==admission['bank'] and observed['state']['epoch']==admission['epoch']
   assert admission['bytes']==admission['admission_readback_bytes']==(admission['slots']*4096 if MODE=='pre-ready' else 0)
   launch=observed['launch']
   if sampled:
    assert launch['sampling_path']=='test_ep_low_latency.measure' and launch['clock_align_mode']=='stream'
    clock=launch['clock_alignment'];assert clock['schema']=='deepep_clock_alignment.v2' and clock['calibration_windows']==4 and clock['calibration_gap_secs']==20 and clock['samples']==64 and clock['lead_us']==2000000
    assert clock['rate_resolved'] is True and clock['residual_validated'] is True
    for key in ['release_skew_max_ns','release_lateness_max_ns','global_max_error_ns']:
     assert math.isfinite(clock[key]),'Nonfinite clock evidence: '+key
    clock_rows.append(clock)
   else:
    assert launch['profiler_active_at_ready_gate'] is False
   value=observed['kernel_us']
   if sampled:
    assert math.isfinite(value) and value>0;durations.append(value);per_rank[rank].append(value);host.append(admission['prefill_host_seconds'])
   else:assert value is None
   slots+=admission['slots']
  (round_summaries if sampled else warmup_summaries).append(dict(round=iteration,bank=admitted[0]['bank'],epoch=admitted[0]['epoch'],slots=slots,task_duration_mean_us=statistics.mean(x['kernel_us'] for x in row['ranks']) if sampled else None,host_prepare_mean_seconds=statistics.mean(x['prefill_host_seconds'] for x in admitted)))
 assert len(durations)==48 and len(list((D/'output'/MODE).glob('round_*/rank_*/diagnostic.json')))==48
 assert len(list((D/'output'/MODE).glob('warmup_*/rank_*/diagnostic.json')))==32
 assert not list((D/'output'/MODE).glob('warmup_*/rank_*/**/kernel_details.csv'))
 assert verify(dataset)['logical_sha256']==manifest['logical_sha256']
 def pct(values,p):
  ordered=sorted(values);at=(len(ordered)-1)*p;i=int(at);return ordered[i]+(ordered[min(i+1,len(ordered)-1)]-ordered[i])*(at-i)
 summary=dict(samples=48,mean_us=statistics.mean(durations),p50_us=pct(durations,.5),p99_us=pct(durations,.99),min_us=min(durations),max_us=max(durations),slowest_rank_mean_us=max(statistics.mean(x) for x in per_rank))
 assert len(clock_rows)==48 and len(list((D/'output'/MODE).glob('round_*/rank_*/clock_alignment.json')))==48
 s.update(status='P04_MODE_PASS',correctness='passed',warmup_rounds=warmup_summaries,rounds=round_summaries,statistics=summary,sampling_path='test_ep_low_latency.measure',clock_align_mode='stream',clock_alignment_records=48,clock_summary=dict(max_release_skew_ns=max(x['release_skew_max_ns'] for x in clock_rows),max_release_lateness_ns=max(x['release_lateness_max_ns'] for x in clock_rows),max_model_error_ns=max(x['global_max_error_ns'] for x in clock_rows),accuracy_statuses=sorted(set(x['accuracy_status'] for x in clock_rows))),host_prepare_seconds=dict(mean=statistics.mean(host),max=max(host)),rank_count=16,task_duration_samples=48,dispatch_task_count=48,boundary_guard='not_instrumented',metadata_evidence=str(D/'output'),performance_interpretation='pending distribution and original clock evidence review; never launch another mode automatically',limits='586 diagnostic, not19 profile or product performance. Original ST measure/prepare/enqueue/finish unchanged, stream mode, warmup0 num_iters1 perf_tail1 per prepared sampled epoch. Two independent unprofiled warmups. Original stream sleep-at release/model evidence, not 56-core wait-table acceptance or first-instruction alignment. No precision limit added or weakened. Physical recv prefix/suffix guard not instrumented. Not comparable to formal 586 graph timing. Normal only; pre-ready and TileXR remain paused.');save()

except Exception as error:
 s.update(status='STOPPED',error=type(error).__name__+': '+str(error)[:350]);(D/'error.txt').write_text(traceback.format_exc())
 lines=[]
 for name in ['process.stderr','process.stdout']:
  path=D/name
  if path.exists():lines+=path.read_text(errors='replace').splitlines()
 s['first_errors']=[line[:300] for line in lines if re.search(r'RuntimeError:|AssertionError:|ValueError:|error:|Error:',line)][:3];save()
brief={k:v for k,v in s.items() if k not in ['command','cpu_affinity']};print(json.dumps(brief,separators=(',',':')))
if s['status']!='P04_MODE_PASS':raise SystemExit(1)
