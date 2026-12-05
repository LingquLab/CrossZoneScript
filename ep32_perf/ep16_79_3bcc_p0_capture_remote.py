import pathlib,json,subprocess,os,shlex,time,socket,hashlib,re,statistics,csv,datetime
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-1038dbb4fdd1-host79-v1');REV='1038dbb4fdd137229de8c35ca25adbba0853167b';b=json.loads((R/'build-result.json').read_text());assert b['revision']==REV and b['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED' and b['reference_profile'] is True
assert MODE=='counts','v4 rejects timed'
assert b['original_A_sdk_verified'] and b['installed_runtime_matches_A'] and b['jit_sdk_headers_match_A']
assert b['sdk_manifest_sha256']=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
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
concurrent_builds=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
 try:
  argv=(proc/'cmdline').read_bytes().split(b'\0');cmd=b' '.join(argv).decode(errors='replace');exe=pathlib.Path(argv[0].decode(errors='replace')).name if argv else ''
  if exe in ['bisheng','ccec','ninja','cmake','make'] or ('setup.py' in cmd and any(x in cmd for x in ['build','bdist_wheel'])):concurrent_builds.append(int(proc.name))
 except OSError:pass
assert not concurrent_builds,'Concurrent build present; no capture: '+str(concurrent_builds)

assert b['reference_profile_enabled'] is True and b['counter_format']=='ep16-fused-early-counts-v4'
D=R/('BS32-'+MODE);assert not D.exists(),'Read diagnostic receipt before replay';D.mkdir();state=R/('diagnostic-'+MODE+'-state.json');assert not state.exists();s={'revision':REV,'baseline_revision':'3bcc45d9a1601d7e46a472120f4a5128f084d2b8','status':'PREPARING','diagnostic_only':True,'B':32,'M':256,'world':16,'phase':'preflight','graph_clock_alignment':False,'clock_reason':'existing ST excludes graph alignment with reference profiling','captures_per_rank':3}
def save():state.write_text(json.dumps(s,indent=2))
def idle(name):
 p=subprocess.run(['/usr/bin/python3',str(R/'check_npu_status.py'),str(R/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(D/(name+'.json')).write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'NPU occupancy unknown or busy at '+name
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
for k in ['RANK','WORLD_SIZE','LOCAL_RANK','LOCAL_WORLD_SIZE','DEEPEP_LL_INIT_TRACE','ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID']:env.pop(k,None)
cache=R/('jit-'+MODE);cache.mkdir(exist_ok=False);env.update(DEEPEP_EP16_RECEIVER_DIAGNOSTIC=MODE,EP_JIT_CACHE_DIR=str(cache))
helpers=R/'counts-v4-runner';helpers.mkdir(exist_ok=True)
for name,data in AUDIT_HELPERS.items():
 target=helpers/name
 if target.exists():assert target.read_bytes()==data,'Audit helper differs'
 else:target.write_bytes(data)
dataset=pathlib.Path('/root/tilexr-build-validation/ep16-deepep-input-b0406146962c-host79-v1/logical-inputs')
s.update(mode=MODE,jit_cache=str(cache),counter_tag='0x45503136524334')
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
 name='ep16-3bcc-p0-1038dbb-'+MODE+'-BS32-'+str(time.time_ns());output=R/'outputs';out=output/name
 args=[b['python'],str(helpers/'p0_3bcc_input_audit.py'),'--reference-script',str(R/'source/tests/elastic/test_ep_low_latency.py'),'--dataset',str(dataset),'--audit',str(D/'input-audit'),'--backend','rdma','--group-backend','tcpstore','--num-processes','16','--num-nodes','1','--node-rank','0','--master-addr','90.90.93.79','--master-port',str(master),'--shmem-ip-port','tcp://90.90.93.79:'+str(shmem),'--num-tokens','32','--num-max-tokens-per-rank','256','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--route','normal','--seed','0','--do-cpu-sync','0','--dispatch-only','--warmup','10','--num-iters','100','--perf-tail','50','--delay-rows','118260','--delay-cols','30720','--ll-reference-profile','--ll-timer-iters','3','--ll-timer-frequency-hz','1000000000','--skip-perf-test','--output-dir',str(output),'--run-name',name]
 s.update(status='RUNNING',output=str(out),command=shlex.join(args),phase='capture',wheel_sha256=b['wheel_sha256'],started_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat());save()
 with (D/'process.stdout').open('wb') as stdout,(D/'process.stderr').open('wb') as stderr:
  p=subprocess.run(['bash','--noprofile','--norc','-c','ulimit -Sn 65536\nexec '+shlex.join(['timeout','--signal=TERM','--kill-after=30s','1200s',*args])],cwd=R,env=env,stdout=stdout,stderr=stderr,timeout=1240)
 s.update(exit=p.returncode);save();idle('post-idle');s['post_idle']=True;save();assert p.returncode==0,'Diagnostic process failed; stop without replay'
 import sys
 sys.path.insert(0,str(helpers));import source_first_logical_inputs as logical
 manifest=logical.verify(dataset);assert manifest['logical_sha256']=='53c4d760eeed2dcb56bbc94748707b0907dd353539cf262bc428dabc82460de9'
 audited=[]
 for label in ['initial','profile_000','profile_001','profile_002']:
  digest=hashlib.sha256()
  for rank in range(16):
   part=D/'input-audit'/label/('rank_%03d'%rank);record=json.loads((part/'native-inputs.json').read_text());assert record['rank']==rank and record['label']==label
   for tensor in sorted(logical.SPECS):
    data=(part/(tensor+'.bin')).read_bytes();assert hashlib.sha256(data).hexdigest()==record['tensors'][tensor]['sha256'];digest.update(logical.framed(rank,tensor,data))
  assert digest.hexdigest()==manifest['logical_sha256'],'Actual native logical hash differs';audited.append({'label':label,'logical_sha256':digest.hexdigest()})
 (D/'input-audit-summary.json').write_text(json.dumps(audited,indent=2))
 report=json.loads((out/'summary.json').read_text());assert report['status']=='completed' and report['world_size']==16 and report['results'][0]['correctness']=='passed'
 assert report['results'][0].get('dispatch') is None,'Counts capture is not formal performance'
 folder=out/'case_00000/normal/ll_reference_profile/dispatch'
 files=sorted(f for f in folder.glob('rank_*/sample_*.json') if not f.name.endswith('.raw.json'))
 raws=sorted(folder.glob('rank_*/sample_*.raw.json'))
 assert len(files)==len(raws)==48,'Expected 16rank x3 raw/report pairs'
 cores=[];phases=[];routes=set();identities=set();probe_counts={};partition_rows=[]
 for f in files:
  item=json.loads(f.read_text());sample=int(f.stem.split('_')[-1]);rank=item['rank'];identities.add((rank,sample))
  raw_file=f.with_name(f.stem+'.raw.json');raw=json.loads(raw_file.read_text())
  assert raw['format']=='ll-reference-raw-v1' and raw['raw']==item['raw']
  assert raw['metadata']['rank']==rank and raw['metadata']['iteration']==sample
  assert raw['metadata']['logical_sha256']==manifest['logical_sha256']
  assert item['format']=='ep16-fused-early-counts-v4' and item['production_parent']=='3bcc45d9a1601d7e46a472120f4a5128f084d2b8'
  assert item['counter_tag']==0x45503136524334 and item['active_aiv']==56 and item['num_tokens']==32 and item['world_size']==16
  assert item['global_last_finish'] is None and item['global_last_finish_missing_reason']
  assert item['metadata']['correctness']=='passed';routes.add(item['metadata']['route_sha256'])
  for row in item['records']:phases.append(dict(rank=rank,sample=sample,**row))
  assert len(item['cores'])==56
  for core in item['cores']:
   row=dict(rank=rank,sample=sample,**core);cores.append(row)
   assert core['business_end_point'] in ['send_drain_end','receive_drain_end'] and core['business_elapsed_ticks']>=0
   if core['role']=='sender':
    key=core['relay_prepare_path'];probe_counts[key]=probe_counts.get(key,0)+1
   else:
    partition=core['receiver_partition'];assert partition['route_wait_inside_planning'] is False
    assert sum(v for v in partition['ticks'].values() if v is not None)==partition['denominator_ticks']
    partition_rows.append(dict(rank=rank,sample=sample,core=core['core'],role=core['role'],**partition))
 assert identities=={(r,i) for r in range(16) for i in range(3)} and len(cores)==2688
 assert routes=={'f659b94843708961e99922d5200b02a18625f28a7bab956baeae5e80edeb9601'}
 verify_script="import sys,json;from pathlib import Path;from deep_ep.utils.ep16_fused_early_parse import parse_fused_early_records;files=sorted(Path(sys.argv[1]).glob('rank_*/sample_*.raw.json'));assert len(files)==48;[parse_fused_early_records(json.loads(p.read_text())['raw'],1e9) for p in files]"
 with (D/'raw-reparse.log').open('wb') as log:
  verified=subprocess.run([b['python'],'-c',verify_script,str(folder)],cwd=R,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=120)
 assert verified.returncode==0,'Saved raw independent reparse failed; see raw-reparse.log'
 receivers=[c for c in cores if c['role']!='sender'];assert len(receivers)==1536
 total_tasks=sum(c['receiver_counters']['tasks'] for c in receivers);assert total_tasks==12288
 groups=[]
 for role in ['sender','receiver_lower','receiver_upper']:
  rr=[c for c in cores if c['role']==role];dur=[c['business_elapsed_ticks'] for c in rr]
  group=dict(role=role,core_records=len(rr),business_local_duration_ticks=dict(mean=statistics.mean(dur),median=statistics.median(dur),max=max(dur)),stages=[])
  for stage in sorted({r['stage'] for r in phases if r['role']==role}):
   vals=[r['total_ticks'] for r in phases if r['role']==role and r['stage']==stage]
   group['stages'].append(dict(stage=stage,mean_ticks=statistics.mean(vals),max_ticks=max(vals)))
  if role!='sender':
   group['counter_totals']={k:sum(c['receiver_counters'][k] for c in rr) for k in rr[0]['receiver_counters']}
   group['partition_mean_fractions']={k:statistics.mean(c['receiver_partition']['fractions'][k] for c in rr if c['receiver_partition']['fractions'][k] is not None) if any(c['receiver_partition']['fractions'][k] is not None for c in rr) else None for k in rr[0]['receiver_partition']['fractions']}
  groups.append(group)
 for name,rows in [('per-core.json',cores),('phases.json',phases),('receiver-partitions.json',partition_rows)]:
  (D/name).write_text(json.dumps(rows,indent=2))
 evidence=dict(format='ep16-fused-early-counts-v4',counter_tag='0x45503136524334',diagnostic_only=True,product_performance=False,clock_alignment=False,global_last_finish=None,global_last_finish_missing_reason='No calibrated cross-core clock domain evidence',probe_path_counts=probe_counts,groups=groups,total_receiver_tasks=total_tasks,logical_sha256=manifest['logical_sha256'],route_sha256=next(iter(routes)),raw_reports=48,raw_files=48,raw_independent_reparse=True,limits='Same-core durations only. No global-last or global critical path. Nested stages overlap; route wait precedes planning. Source fused interval includes early relay preparation on hit. Scalar issue is not DMA completion or target stall. Clock conversion assumes 1GHz, not calibrated frequency. Counts and fixed stage clocks perturb execution. Native-byte D2H/agree before initial/profile calls also perturb cache and scheduling; no formal26.5us performance comparison.')
 (D/'counts-v4-summary.json').write_text(json.dumps(evidence,indent=2))
 s.update(status='DIAGNOSTIC_CAPTURE_PASS',phase='complete',correctness='passed',rank_count=16,captures=48,core_records=2688,route_sha256=next(iter(routes)),counter_evidence=str(D/'counts-v4-summary.json'));save()
 brief=dict(status=s['status'],root=str(R),revision=REV,mode=MODE,production_parent=s['baseline_revision'],wheel_sha256=b['wheel_sha256'],correctness='passed',ranks=16,captures=48,core_records=2688,post_idle=True,evidence=str(D/'counts-v4-summary.json'),**evidence)

except Exception as e:
 s.update(saved_raw_files=len(list((R/'outputs').glob('**/sample_*.raw.json'))),saved_report_files=len([f for f in (R/'outputs').glob('**/sample_*.json') if not f.name.endswith('.raw.json')]),raw_search_root=str(R/'outputs'),status='STOPPED',error=type(e).__name__+': '+str(e)[:350]);text=(D/'process.stderr').read_text(errors='replace') if (D/'process.stderr').exists() else '';s['first_errors']=[x[:400] for x in text.splitlines() if re.search(r'error:|RuntimeError:|AssertionError:|Error:',x)][:5];save();brief={k:v for k,v in s.items() if k not in ['command']}
text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<14000;print(text)

if s['status']!='DIAGNOSTIC_CAPTURE_PASS':raise SystemExit(1)
