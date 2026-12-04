import pathlib,json,subprocess,os,shlex,time,socket,hashlib,re,statistics,csv,datetime
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-e18443d79073-host79-v1');REV='e18443d7907390374fadf9a43b0b6a6960558d12';b=json.loads((R/'build-result.json').read_text());assert b['revision']==REV and b['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED' and b['reference_profile'] is True
P=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-4ddd8646ab23-host79-v1/dispatch-state.json');assert json.loads(P.read_text())['status']=='PASSED_32','P2b group not complete'
D=R/'BS32-diagnostic';assert not D.exists(),'Read diagnostic receipt before replay';D.mkdir();state=R/'diagnostic-state.json';assert not state.exists();s={'revision':REV,'baseline_revision':'481dfd1d0e2b96e64200019bb415567a7356b52b','status':'PREPARING','diagnostic_only':True,'B':32,'M':256,'world':16,'phase':'preflight','graph_clock_alignment':False,'clock_reason':'existing ST excludes graph alignment with reference profiling','captures_per_rank':3}
def save():state.write_text(json.dumps(s,indent=2))
def idle(name):
 p=subprocess.run(['/usr/bin/python3',str(R/'check_npu_status.py'),str(R/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(D/(name+'.json')).write_text(p.stdout);assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'NPU occupancy unknown or busy at '+name
raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
for k in ['RANK','WORLD_SIZE','LOCAL_RANK','LOCAL_WORLD_SIZE','DEEPEP_LL_INIT_TRACE','ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','NPU_VISIBLE_DEVICES','ASCEND_DEVICE_ID']:env.pop(k,None)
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
 name='ep16-P0-e18443d-BS32-'+str(time.time_ns());output=R/'outputs';out=output/name
 args=[b['python'],str(R/'source/tests/elastic/test_ep_low_latency.py'),'--backend','rdma','--group-backend','tcpstore','--num-processes','16','--num-nodes','1','--node-rank','0','--master-addr','90.90.93.79','--master-port',str(master),'--shmem-ip-port','tcp://90.90.93.79:'+str(shmem),'--num-tokens','32','--num-max-tokens-per-rank','256','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--route','normal','--seed','0','--do-cpu-sync','0','--dispatch-only','--warmup','10','--num-iters','100','--perf-tail','50','--delay-rows','118260','--delay-cols','30720','--ll-reference-profile','--ll-timer-iters','3','--ll-timer-frequency-hz','1000000000','--skip-perf-test','--output-dir',str(output),'--run-name',name]
 s.update(status='RUNNING',output=str(out),command=shlex.join(args),phase='capture',wheel_sha256=b['wheel_sha256'],started_UTC=datetime.datetime.now(datetime.timezone.utc).isoformat());save()
 with (D/'process.stdout').open('wb') as stdout,(D/'process.stderr').open('wb') as stderr:
  p=subprocess.run(['bash','--noprofile','--norc','-c','ulimit -Sn 65536\nexec '+shlex.join(['timeout','--signal=TERM','--kill-after=30s','1200s',*args])],cwd=R,env=env,stdout=stdout,stderr=stderr,timeout=1240)
 s.update(exit=p.returncode);save();idle('post-idle');s['post_idle']=True;save();assert p.returncode==0,'Diagnostic process failed; stop without replay'
 report=json.loads((out/'summary.json').read_text());assert report['status']=='completed' and report['world_size']==16 and report['results'][0]['correctness']=='passed';assert 'dispatch' not in report['results'][0] or report['results'][0]['dispatch'] is None,'Diagnostic must not become a formal timing result'
 files=sorted(out.glob('case_00000/normal/ll_reference_profile/dispatch/rank_*/sample_*.json'));assert len(files)==48,'Expected16 ranks times3 captures';phases=[];cores=[];routes=set()
 for f in files:
  item=json.loads(f.read_text());assert item['format']=='ep16-p0-stage-cycles-v1' and item['active_aiv']==56 and item['num_tokens']==32 and item['world_size']==16;rank=item['rank'];sample=int(f.stem.split('_')[-1]);routes.add(item['metadata']['route_sha256']);assert item['metadata']['correctness']=='passed'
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
 longest=[]
 for rank in range(16):
  for sample in range(3):
   rows=[x for x in cores if x['rank']==rank and x['sample']==sample];longest.append(max(rows,key=lambda x:x['kernel_ticks']))
 hot=sorted([x for x in summary if x['stage'] not in ['kernel_envelope','run','entry_to_run']],key=lambda x:x['mean_ticks'],reverse=True)
 s.update(status='DIAGNOSTIC_CAPTURE_PASS',phase='complete',correctness='passed',rank_count=16,captures=48,core_records=len(cores),route_sha256=next(iter(routes)),phase_summary=summary,longest_core_records=longest,frequency_note='raw cycles retained; us assumes1GHz; no cross-core absolute subtraction');save()
 brief={'status':s['status'],'root':str(R),'revision':REV,'correctness':'passed','ranks':16,'captures':48,'core_records':len(cores),'post_idle':True,'top_phase_envelopes':hot[:7],'core40_longest_duration_samples':sum(x['core']==40 for x in longest),'phase_summary':str(D/'phase-summary.json'),'per_core':str(D/'cores.csv'),'raw_profiles':str(out/'case_00000/normal/ll_reference_profile/dispatch'),'interpretation':'diagnostic perturbation; nested envelopes overlap; issue endpoints are not DMA intervals; us assumes1GHz'}
except Exception as e:
 s.update(status='STOPPED',error=type(e).__name__+': '+str(e)[:350]);text=(D/'process.stderr').read_text(errors='replace') if (D/'process.stderr').exists() else '';s['first_errors']=[x[:400] for x in text.splitlines() if re.search(r'error:|RuntimeError:|AssertionError:|Error:',x)][:5];save();brief={k:v for k,v in s.items() if k not in ['command']}
text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<3800;print(text)
