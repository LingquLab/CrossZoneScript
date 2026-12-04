import pathlib,json,subprocess,os,shlex,time,socket,hashlib,re,statistics,csv,datetime
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-53070423684a-host79-v1');REV='53070423684ab3e7bb62c346b6ea58c767e68c15';b=json.loads((R/'build-result.json').read_text());assert b['revision']==REV and b['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED' and b['reference_profile'] is True
assert MODE in ['counts','timed']
if MODE=='timed':assert json.loads((R/'diagnostic-counts-state.json').read_text())['status']=='DIAGNOSTIC_CAPTURE_PASS','counts must pass before timed'
# Read-only no-replay preflight before any creation or launch.
existing=[str(p) for p in [R/('diagnostic-'+MODE+'-state.json'),R/('BS32-'+MODE)] if p.exists()]
owned=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  if str(R) in cmd and 'test_ep_low_latency.py' in cmd:owned.append(int(proc.name))
 except OSError:pass
assert not existing and not owned,'Existing capture state/process; inspect instead of replay: '+str((existing,owned))
assert b['wheel_sha256']=='5c37c69d7f4f76c7ab3fd75b0bd646a3d777cf926f17921249d7d4ad74610f57' and b['reference_profile_enabled'] is True
D=R/('BS32-'+MODE);assert not D.exists(),'Read diagnostic receipt before replay';D.mkdir();state=R/('diagnostic-'+MODE+'-state.json');assert not state.exists();s={'revision':REV,'baseline_revision':'481dfd1d0e2b96e64200019bb415567a7356b52b','status':'PREPARING','diagnostic_only':True,'B':32,'M':256,'world':16,'phase':'preflight','graph_clock_alignment':False,'clock_reason':'existing ST excludes graph alignment with reference profiling','captures_per_rank':3}
def save():state.write_text(json.dumps(s,indent=2))
def idle(name):
 p=subprocess.run(['/usr/bin/python3',str(R/'check_npu_status.py'),str(R/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(D/(name+'.json')).write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'NPU occupancy unknown or busy at '+name
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
for k in ['RANK','WORLD_SIZE','LOCAL_RANK','LOCAL_WORLD_SIZE','DEEPEP_LL_INIT_TRACE','ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID']:env.pop(k,None)
cache=R/('jit-'+MODE);cache.mkdir(exist_ok=False);env.update(DEEPEP_EP16_RECEIVER_DIAGNOSTIC=MODE,EP_JIT_CACHE_DIR=str(cache))
s.update(mode=MODE,jit_cache=str(cache),counter_tag='0x45503136524332' if MODE=='counts' else '0x45503136525432')
env.update(OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',ASCEND_PROF_SK_ON='0',ASCEND_LAUNCH_BLOCKING='0',debug_op_exec_trace='0',PYTHONFAULTHANDLER='1',PYTHONUNBUFFERED='1')
save()
try:
 assert hashlib.sha256(pathlib.Path(b['wheel']).read_bytes()).hexdigest()==b['wheel_sha256'];idle('pre-idle')
 assert subprocess.check_output(['git','-C',str(R/'source'),'rev-parse','HEAD'],text=True).strip()==REV
 ports=[]
 for _ in range(2):
  sock=socket.socket();sock.bind(('0.0.0.0',0));ports.append((sock,sock.getsockname()[1]))
 master,shmem=[v for _,v in ports]
 for sock,_ in ports:sock.close()
 name='ep16-receiver-envelopes-5307042-'+MODE+'-BS32-'+str(time.time_ns());output=R/'outputs';out=output/name
 args=[b['python'],str(R/'source/tests/elastic/test_ep_low_latency.py'),'--backend','rdma','--group-backend','tcpstore','--num-processes','16','--num-nodes','1','--node-rank','0','--master-addr','90.90.93.79','--master-port',str(master),'--shmem-ip-port','tcp://90.90.93.79:'+str(shmem),'--num-tokens','32','--num-max-tokens-per-rank','256','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--route','normal','--seed','0','--do-cpu-sync','0','--dispatch-only','--warmup','10','--num-iters','100','--perf-tail','50','--delay-rows','118260','--delay-cols','30720','--ll-reference-profile','--ll-timer-iters','3','--ll-timer-frequency-hz','1000000000','--skip-perf-test','--output-dir',str(output),'--run-name',name]
 s.update(status='RUNNING',output=str(out),command=shlex.join(args),phase='capture',wheel_sha256=b['wheel_sha256'],started_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat());save()
 with (D/'process.stdout').open('wb') as stdout,(D/'process.stderr').open('wb') as stderr:
  p=subprocess.run(['bash','--noprofile','--norc','-c','ulimit -Sn 65536\nexec '+shlex.join(['timeout','--signal=TERM','--kill-after=30s','1200s',*args])],cwd=R,env=env,stdout=stdout,stderr=stderr,timeout=1240)
 s.update(exit=p.returncode);save();idle('post-idle');s['post_idle']=True;save();assert p.returncode==0,'Diagnostic process failed; stop without replay'
 report=json.loads((out/'summary.json').read_text());assert report['status']=='completed' and report['world_size']==16 and report['results'][0]['correctness']=='passed';assert 'dispatch' not in report['results'][0] or report['results'][0]['dispatch'] is None,'Diagnostic must not become a formal timing result'
 files=sorted(out.glob('case_00000/normal/ll_reference_profile/dispatch/rank_*/sample_*.json'));assert len(files)==48,'Expected16 ranks times3 captures';phases=[];cores=[];routes=set()
 for f in files:
  item=json.loads(f.read_text());assert item['format']=='ep16-receiver-envelopes-v2' and item['envelope_mode']==MODE and item['counter_tag']==(0x45503136524332 if MODE=='counts' else 0x45503136525432) and item['active_aiv']==56 and item['num_tokens']==32 and item['world_size']==16;rank=item['rank'];sample=int(f.stem.split('_')[-1]);routes.add(item['metadata']['route_sha256']);assert item['metadata']['correctness']=='passed'
  for rec in item['records']:phases.append(dict(rank=rank,sample=sample,**rec))
  for core in item['cores']:
   points=core['points'];cores.append({'rank':rank,'sample':sample,'core':core['core'],'role':core['role'],'kernel_ticks':points['before_finalize']-points['kernel_entry'],'run_ticks':points['run_end']-points['run_begin'],**core['traffic']})
 assert len(cores)==16*3*56 and len(routes)==1
 for name,rows in [('phases.csv',phases),('cores.csv',cores)]:
  with (D/name).open('w',newline='') as f:writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
 def stats(values):return {'samples':len(values),'median_ticks':statistics.median(values),'mean_ticks':statistics.mean(values),'max_ticks':max(values),'assumed_us_mean':statistics.mean(values)/1000}
 groups={}
 for row in phases:
  group='core40' if row['core']==40 else row['role'];groups.setdefault((group,row['stage']),[]).append(row['total_ticks'])
 summary=[{'group':group,'stage':stage,**stats(values)} for (group,stage),values in sorted(groups.items())];(D/'phase-summary.json').write_text(json.dumps(summary,indent=2));(D/'per-core.json').write_text(json.dumps(cores,indent=2))
 assert routes=={'f659b94843708961e99922d5200b02a18625f28a7bab956baeae5e80edeb9601'},'Route hash differs from previous P0'
 counterrows=[]
 for f in files:
  item=json.loads(f.read_text());sample=int(f.stem.split('_')[-1])
  for core in item['cores']:
   if core['core']<24:continue
   c=core['receiver_counters'];tasks=c['tasks'];points=core['points'];ready=points['first_data_ready']
   assert tasks==c['issued']==c['payload_loads']==c['ready_hits']==c['output_calls']==c['output_rows']==c['output_count1'] and not any(c[k] for k in ['output_count2','output_count3','output_count4','output_count_other'])
   counterrows.append(dict(rank=item['rank'],sample=sample,core=core['core'],group='core40' if core['core']==40 else core['role'],**c,**core['receiver_envelopes'],first_ready_after_ticks=None if not tasks else points['payloads_issued']-ready,first_ready_after_ticks_per_task=None if not tasks else (points['payloads_issued']-ready)/tasks))
 (D/'receiver-counts-per-core.json').write_text(json.dumps(counterrows,indent=2))
 tile=pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-b0406146962c-host79-v1/full-stage/receiver-event-counts-per-core.json');tile_rows=json.loads(tile.read_text());ti={(x['rank'],x['sample'],x['core']):x for x in tile_rows};assert len(ti)==len(counterrows)==1536
 assert sum(x['tasks'] for x in counterrows)==12288
 assert all(x['tasks']==ti[x['rank'],x['sample'],x['core']]['tasks'] and x['payload_loads']==ti[x['rank'],x['sample'],x['core']]['load_events'] for x in counterrows),'Per-core task/load distribution mismatch'
 aggregated=[]
 for group in ['receiver_lower','receiver_upper','core40']:
  rr=[x for x in counterrows if x['group']==group];total=sum(x['tasks'] for x in rr);totals={k:sum(x[k] for x in rr) for k in item['counter_names']+item['envelope_fields']};old=[ti[x['rank'],x['sample'],x['core']] for x in rr]
  aggregated.append({'group':group,'records':len(rr),'totals':totals,'tasks_histogram':{str(k):sum(x['tasks']==k for x in rr) for k in sorted(set(x['tasks'] for x in rr))},'sampled_tasks_per_task':totals['sampled_tasks']/total,'first_ready_after_ticks_per_task_nonempty_mean':statistics.mean(x['first_ready_after_ticks_per_task'] for x in rr if x['tasks']),'tilexr_issue_chunks_total':sum(x['issue_chunks'] for x in old),'per_core_ready_chunks_equal_tilexr':all(x['ready_chunks']==ti[x['rank'],x['sample'],x['core']]['issue_chunks'] for x in rr)})
 evidence={'mode':MODE,'groups':aggregated,'per_core_tasks_loads_match_tilexr':True,'total_tasks':12288,'route_sha256':next(iter(routes)),'limits':'P2a diagnostic, not P4; counts adds no new Clock, timed adds per-call Scalar clocks. MTE2_V Wait consumes on Vector, MTE3_MTE2 on MTE2, V_MTE3 on MTE3; small Scalar ticks do not exclude downstream stalls. Nested stages overlap; ticks/task not pure cost; us assumes1GHz'};(D/'receiver-counts-summary.json').write_text(json.dumps(evidence,indent=2))
 s.update(status='DIAGNOSTIC_CAPTURE_PASS',phase='complete',correctness='passed',rank_count=16,captures=48,core_records=len(cores),route_sha256=next(iter(routes)),counter_evidence=str(D/'receiver-counts-summary.json'));save()
 brief={'status':s['status'],'root':str(R),'revision':REV,'mode':MODE,'jit_cache':str(cache),'production_parent':s['baseline_revision'],'wheel_sha256':b['wheel_sha256'],'correctness':'passed','ranks':16,'captures':48,'post_idle':True,**evidence,'per_core':str(D/'receiver-counts-per-core.json')}

except Exception as e:
 s.update(status='STOPPED',error=type(e).__name__+': '+str(e)[:350]);text=(D/'process.stderr').read_text(errors='replace') if (D/'process.stderr').exists() else '';s['first_errors']=[x[:400] for x in text.splitlines() if re.search(r'error:|RuntimeError:|AssertionError:|Error:',x)][:5];save();brief={k:v for k,v in s.items() if k not in ['command']}
text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<10000;print(text)

if s['status']!='DIAGNOSTIC_CAPTURE_PASS':raise SystemExit(1)
