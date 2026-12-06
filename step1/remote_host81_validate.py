"""Host81 CANN9.3: exact Direct validation plus separate official Dispatch clocks."""
import json,os,re,signal,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root'])
assert cfg['host']=='90.90.93.81' and cfg['revision']=='a474ffcafa46278ce26f5c3db55e58a303556798'
run=root/('host81-acceptance-'+str(time.time_ns()));run.mkdir()
report=dict(root=str(root),run=str(run),host=cfg['host'],revision=cfg['revision'],cann=cfg['cann'])

def owned(name,command,env,limit=600,allow_nonzero=False):
 log=run/(name+'.log');begin=time.monotonic()
 with log.open('w') as f:
  p=subprocess.Popen([str(a) for a in command],cwd=str(root),env=env,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
  (run/'active.json').write_text(json.dumps(dict(name=name,pgid=p.pid)))
  try:rc=p.wait(timeout=limit)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=8)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
   raise RuntimeError('Owned phase timed out: '+name)
 if rc:
  lines=log.read_text(errors='replace').splitlines()
  report['first_errors']=[s[:220] for s in lines if re.search('error:|AssertionError|RuntimeError|ValueError|Compile failed',s)][:4]
 assert rc==0 or allow_nonzero,'Phase failed: '+name
 return round(time.monotonic()-begin,1)

def clear(label):
 p=subprocess.run(['python3',str(root/'scripts/clear_devices_for_test.py')],capture_output=True,text=True,timeout=80)
 (run/(label+'-cleanup.stdout.log')).write_text(p.stdout);(run/(label+'-cleanup.stderr.log')).write_text(p.stderr)
 assert p.returncode==0,'Cleanup/admission failed: '+label
 d=json.loads(p.stdout);assert d['post']['idle16']
 return d['post']
def parse_st_dispatch(report_path):
    data = json.loads(report_path.read_text(encoding="utf-8"))
    out = {}
    for r in data.get("results", []):
        b = r["config"]["B"]
        d = r.get("dispatch", {})
        ranks = d.get("ranks", [])
        means = [x.get("mean_us") for x in ranks if isinstance(x, dict) and x.get("mean_us") is not None]
        p50s = [x.get("p50_us") for x in ranks if isinstance(x, dict) and x.get("p50_us") is not None]
        p99s = [x.get("p99_us") for x in ranks if isinstance(x, dict) and x.get("p99_us") is not None]
        out[f"bs{b}"] = {
            "slow_mean": round(d.get("slowest_rank_mean_us", max(means) if means else -1), 2),
            "med_mean": round(sorted(means)[len(means) // 2], 2) if means else -1,
            "slow_p50": round(max(p50s), 2) if p50s else -1,
            "slow_p99": round(max(p99s), 2) if p99s else -1,
        }
    return out

try:
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+cfg['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
 env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='direct',DEEPEP_UBX_EP16_COMBINE_MODE='v1',DEEPEP_UBX_EP16_DIRECT_SEND_CORES='24',DEEPEP_UBX_EP16_COMBINE_META='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for key in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[key]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 report['pre']=clear('pre')
 report['phase']='exact-correctness'
 owned('exact-correctness',['python3',root/'scripts/remote_device.py',root/'config.json','full'],env,700,allow_nonzero=True)
 checks=sorted(root.glob('full-*/receipt.json'));assert checks
 d=json.loads(checks[-1].read_text());assert d.get('device_exit_code')==0 and d.get('case_count')==21
 report['exact']={k:d[k] for k in ('status','case_count','pre','post')}
 common=[py,st,'--backend','rdma','--num-processes','16','--num-nodes','1','--num-tokens','32','64','128','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--do-cpu-sync','0','--seed','1','--route','normal','--correctness-repeats','1','--master-addr','127.0.0.1']
 for meta,label,port in [('0','dispatch_d0',30111),('1','dispatch_d1',30121)]:
  report['phase']=label
  for attempt in range(2):
   name=label+'_try'+str(attempt+1);clear(name);output=run/(name+'.json')
   command=common+['--dispatch-only','--clock-align','--clock-align-mode','graph','--clock-align-replays','1','--clock-align-lead-us','1000000','--clock-align-interval-us','1000','--clock-align-calibration-windows','3','--clock-align-calibration-gap-secs','1.0','--warmup','4','--num-iters','50','--perf-tail','50','--master-port',str(port),'--shmem-ip-port','tcp://127.0.0.1:'+str(port+1),'--output-dir',run/(name+'-traces'),'--run-name',name,'--output',output]
   owned(name,command,dict(env,DEEPEP_UBX_EP16_COMBINE_META=meta,DEEPEP_UBX_EP16_COMBINE_PATH='pair' if meta=='0' else 'direct'))
   values=parse_st_dispatch(output);assert set(values)=={'bs32','bs64','bs128'} and all(v['slow_mean']>0 for v in values.values())
   post=check_cards_idle();report[name]=dict(values=values,post=post)
   if post['idle16']:break
   assert attempt==0,'Second isolation failure: '+label
 report['phase']='official_d1_functional';clear('d1_functional')
 command=common+['--skip-perf-test','--repeat-combine','2','--master-port','30131','--shmem-ip-port','tcp://127.0.0.1:30132','--output-dir',run/'d1-functional-traces','--run-name','d1-functional','--output',run/'d1-functional.json']
 report['official_d1_functional_s']=owned('official_d1_functional',command,env)
 report['phase']='combine-clock'
 for attempt in range(2):
  name='combine_try'+str(attempt+1);clear(name)
  owned(name,['python3',root/'scripts/remote_bench_pipeline.py',root/'config.json'],env,700,allow_nonzero=True)
  receipts=sorted(root.glob('clock-pipeline-*/receipt.json'));d=json.loads(receipts[-1].read_text())
  assert set(d.get('results',{}).get('c24_seed1',{}))=={'v1_bs32','v1_bs64','v1_bs128'}
  report[name]=dict(run=d['run'],columns=['slow_mean','slow_p99','tail10_slow_mean'],values={case:[v[k] for k in ('slow_mean','slow_p99','tail10_slow_mean')] for case,v in d['results']['c24_seed1'].items()},post=d['post'])
  if d['post']['idle16']:break
  assert attempt==0,'Second combine isolation failure'
 report.update(status='PASS',phase='complete')
except Exception as exc:report.update(status='FAIL',error=str(exc)[-250:])
report['post']=check_cards_idle()
if not report['post']['idle16']:report['status']='FAIL'
(run/'receipt.json').write_text(json.dumps(report,indent=2))
s=json.dumps(report,ensure_ascii=True,separators=(',',':'));assert len(s.encode())<3000;print(s)
raise SystemExit(0 if report['status']=='PASS' else 1)
