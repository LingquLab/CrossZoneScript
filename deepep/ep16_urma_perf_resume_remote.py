"""Resume only unstarted payload cases, waiting for an idle server and refreshing expired clock models."""
import argparse,contextlib,hashlib,json,os,pathlib,re,subprocess,sys,time,traceback
base=pathlib.Path(sys.argv[1]);prefix=base.parents[1]
prepare=json.loads((base/'prepare-result.json').read_text())
old=json.loads((base/'run-result.json').read_text())
assert old['state']=='failed' and old['error']=='server busy/unknown; workload not started'
assert old['failed_stage']['path']=='within_4p' and old['failed_stage']['bs']==1
assert not list((base/'results').glob('*/tokens*')), 'payload cases already exist; inspect before replay'
assert not (base/'resume-result.json').exists(), 'resume attempt exists'
for artifact in prepare['artifacts']:
 p=pathlib.Path(artifact['path']);assert hashlib.sha256(p.read_bytes()).hexdigest()==artifact['sha256']
for key in list(os.environ):
 if key.startswith(('TILEXR_','UBX_')) or key in ('ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES'):os.environ.pop(key,None)
os.environ['TILEXR_UDMA_ROOTINFO_PATH']='/etc/new_hccl_rootinfo.json'
os.environ['TILEXR_LOG_LEVEL']='info'
os.environ['LD_LIBRARY_PATH']=':'.join([prepare['build'],prepare['runtime_install']+'/lib',
 '/usr/local/Ascend/driver/lib64/driver',os.environ.get('LD_LIBRARY_PATH','')])
assert hashlib.sha256(pathlib.Path(os.environ['TILEXR_UDMA_ROOTINFO_PATH']).read_bytes()).hexdigest()==old['rootinfo_sha256']
probe=prefix/'urma-connect-c8cda59a7ffa';current={'stage':'wait_idle'};checks=[];deadline=time.monotonic()+900

def occupancy(wait=120):
 budget=deadline-time.monotonic()
 assert budget>wait+30, 'bounded performance window expired'
 command=['/usr/bin/python3',str(probe/'ops/npu_status.py'),str(probe/'env_list.json')]
 if wait:command+=['--wait-timeout',str(wait),'--interval','5']
 r=subprocess.run(command,capture_output=True,text=True,timeout=wait+40)
 report=json.loads(r.stdout);checks.append({'stage':dict(current),'exit_code':r.returncode,**report})
 (base/'resume-occupancies.json').write_text(json.dumps(checks))
 assert r.returncode==0 and report.get('safe_to_use'), 'server busy/unknown; workload not started'

sys.path.insert(0,str(pathlib.Path(prepare['source'])/'tests/hardware'))
import run_ep16_first_hop as benchmark
args=argparse.Namespace(build=pathlib.Path(prepare['build']),output=base/'results',port=19500,exchange=True,
 forwarders=36,urma=True,clock_install=pathlib.Path(prepare['clock_install']),path=None,
 warmup=10,measured=50,tick_hz=1000000000)
summary={};compact=[]
try:
 with (base/'resume.stdout').open('w') as out,(base/'resume.stderr').open('w') as err:
  with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
   for group,(path,devices) in enumerate(benchmark.EXCHANGE_DEVICES.items()):
    summary[path]={};group_dir=args.output/path;group_dir.mkdir(exist_ok=True)
    models=group_dir/'clock-calibration';refresh=0
    for index,tokens in enumerate(benchmark.LARGE_EXCHANGE_TOKEN_COUNTS):
     current.update(stage='benchmark_preflight',path=path,devices=list(devices),bs=tokens);occupancy()
     valid=all((models/f'local{r}.model').is_file() for r in range(4))
     if valid:valid=all(0<=time.time()*1000-int((models/f'local{r}.model').read_text().split()[-1])<180000 for r in range(4))
     if not valid:
      assert deadline-time.monotonic()>300, 'insufficient time to calibrate and launch safely'
      if models.exists():refresh+=1;models=group_dir/f'clock-calibration-resume{refresh}'
      current.update(stage='clock_calibration');benchmark.calibrate_local(args.build,args.clock_install,devices,['']*4,
       args.port+720+group,models)
      current.update(stage='benchmark_preflight');occupancy()
     assert deadline-time.monotonic()>300, 'bounded performance window expired before payload launch'
     current.update(stage='benchmark');directory=group_dir/f'tokens{tokens}'
     result=benchmark.run_case(args,directory,path,devices,tokens,args.port+(group*9+index)*40,models)
     audit=[]
     for rank in range(4):
      rows=[json.loads(line) for line in (directory/f'rank{rank}.timings.jsonl.queues.jsonl').read_text().splitlines()]
      assert len(rows)==36 and len({r['sq'] for r in rows})==36 and len({r['cq'] for r in rows})==36
      assert all(r['sq_head']==r['sq_tail'] and r['consumed_cqe']==r['submitted_so'] for r in rows)
      assert sum(r['sq_head'] for r in rows)==60*3*tokens
      assert sum(r['consumed_cqe'] for r in rows)==60*3*min(tokens,12)
      log=(directory/f'rank{rank}.log').read_text(errors='replace')
      routes=re.findall(r'EP16 shared route rank=(\d+) qp=(\d+) peer=(\d+) remoteQp=(\d+) localEid=(\d+) remoteEid=(\d+) sq=(\d+) cq=(\d+)',log)
      assert len(routes)==36 and len({r[4] for r in routes})==(3 if group==0 else 1)
      audit.append({'rank':rank,'physical_qps':36,'selected_eids':len({r[4] for r in routes}),
       'sq_bbs':sum(r['sq_head'] for r in rows),'so_cqes':sum(r['consumed_cqe'] for r in rows)})
     current.update(stage='post_case_idle');occupancy(wait=0)
     (directory/'queue-audit-summary.json').write_text(json.dumps(audit))
     summary[path][str(tokens)]=result
     compact.append({'path':path,'bs':tokens,'mean_us':result['slowest_rank']['mean_us'],
      'p95_us':result['slowest_rank']['p95_us'],'aggregate_GBps':result['aggregate_effective_GBps'],
      'rank_mean_us':result['rank_mean_us'],'per_rank_mean_us':{r:v['mean_us'] for r,v in result['per_rank'].items()},
      'bytes_per_rank':result['bytes_per_rank'],'active_qps_per_rank':result['active_qps_per_rank']})
     (base/'resume-completed-cases.json').write_text(json.dumps(compact))
 (args.output/'summary.json').write_text(json.dumps(summary))
 report={'passed':True,'revision':prepare['revision'],'results':str(args.output),'cases':compact,
  'occupancy_checks':len(checks),'final_occupancy':checks[-1]['summary']}
 (base/'resume-result.json').write_text(json.dumps(report));print(json.dumps(report),flush=True)
except BaseException as error:
 report={'passed':False,'stage':dict(current),'error':str(error),'completed_cases':compact,'results':str(args.output)}
 (base/'resume-result.json').write_text(json.dumps(report));print(json.dumps(report),flush=True)
 with (base/'resume-exception.log').open('w') as log:traceback.print_exc(file=log)
 for p in sorted(args.output.glob('**/*.log')):
  if p.parent.name=='tokens'+str(current.get('bs')):
   print(json.dumps({'file':str(p),'tail':p.read_text(errors='replace')[-1500:]}),flush=True)
 raise SystemExit(1)
