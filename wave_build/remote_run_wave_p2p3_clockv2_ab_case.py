"""Run four P3 BS256 candidates; reuse historical baseline and admit idle devices."""
import datetime,json,os,random,shlex,socket,subprocess,sys,time
from pathlib import Path
root=Path(ROOT)
prepared=json.loads((root/'prepare-receipt.json').read_text());assert prepared['status']=='PREPARED'
assert prepared['revision']==EXPECTED_REV and prepared['plan_abi']==EXPECTED_ABI
assert all(c['mode']!='baseline' for c in CASES)
cfg=json.loads((root/'config.json').read_text());bs=cfg['bs']
assert bs==256
settings=dict(warmup=10,iters=50,perf_tail=50)
overrides=globals().get('BENCHMARK_SETTINGS',{})
assert set(overrides)<=set(settings),'Unknown benchmark setting'
settings.update(overrides)
assert all(type(x) is int for x in settings.values())
assert settings['warmup']>=0 and 1<=settings['perf_tail']<=settings['iters']
receipt=root/'benchmark-receipt.json'
previous=json.loads(receipt.read_text()) if receipt.is_file() else None
if previous:
 assert previous.get('status')=='WAITING_FOR_IDLE' and not previous.get('active'), 'Inspect active/failed cases; never replay'
 assert previous.get('requested_cases')==CASES, 'Preserve existing matrix identity'
 assert all(previous['settings'][k]==v for k,v in settings.items()), 'Do not change sampling settings while resuming'
 completed=set(previous.get('results',{}))
 assert completed==set(previous.get('runs',{}))==set(previous.get('correctness',{})), 'Incomplete case evidence; do not replay'
 assert all(r.get('status')=='EXITED' and r.get('exit_code')==0 for r in previous.get('runs',{}).values())
 assert all(r.get('status')=='EXACT_PASS' for r in previous.get('correctness',{}).values())
 (root/('benchmark-receipt-before-resume-'+str(time.time_ns())+'.json')).write_text(receipt.read_text())
state=dict(host=cfg['host'],bs=bs,status='STARTING',device_launch=False,signals_sent=False,results={},correctness={},runs={},settings=dict(ep=16,hidden=3584,experts=384,topk=8,capacity=512,seed=1,warmup=settings['warmup'],iters=settings['iters'],perf_tail=settings['perf_tail'],clock_lead_us=2000000,clock_interval_us=10000),runtimes=prepared['runtimes'])
if previous:state=previous
versions=[case['name'] for case in CASES]
state['requested_cases']=CASES
state['historical_baseline']=dict(host='90.90.93.79',bs=256,revision='a58af67c438e689ee9de3e3348a3c2e519513834',slow_mean_us=116.87662,slow_p99_us=120.206,reexecuted=False)
def save():receipt.write_text(json.dumps(state,indent=2))
def occupancy():
 inventory={'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':cfg['host'],'ssh':'local'}]}
 q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)
 assert q.returncode in (0,1,3),'Occupancy query failed'
 d=json.loads(q.stdout)['environments'][0]
 return dict(status=d['status'],devices=d['devices'],checked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
def admit():
 end=time.monotonic()+120;clean=0
 while True:
  view=occupancy();state['current_occupancy']=view;save()
  if view['status']=='indeterminate':return False
  clean=clean+1 if view['status']=='idle' else 0
  if clean==2:return True
  if time.monotonic()>=end:return False
  time.sleep(5)
used_port_bases=set()
def port():
 with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
try:
 for case in CASES:
  version=case['name'];mode=case['mode']
  if version in state['results']:continue
  state['phase']=version;state['status']='WAITING_FOR_IDLE';save()
  if not admit():
   state['status']='WAITING_FOR_IDLE';break
  runtime=prepared['runtimes']['baseline' if version=='baseline' else 'wave'];py=runtime['python']
  output=root/'results'/version;assert not output.exists(),'Preserve previous output; do not replay'
  master=port();bootstrap=port();base=random.choice([n for n in range(40000,60000,500) if n not in used_port_bases]);used_port_bases.add(base)
  # Command-local ports; do not alter machine-wide HCCL/SHMEM configuration.
  values=dict(DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:'+str(bootstrap),DEEPEP_SHMEM_DENSE_QPS='0',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1',HCCL_NPU_SOCKET_PORT_RANGE=str(base)+'-'+str(base+199),HCCL_HOST_SOCKET_PORT_RANGE=str(base+200)+'-'+str(base+399),EP_JIT_CACHE_DIR=str(root/'jit-cache'/version))
  prefix='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+' >/dev/null 2>&1\n'
  for key,value in values.items():prefix+='export '+key+'='+shlex.quote(value)+'\n'
  args=[py,'-m','torch.distributed.run','--nproc-per-node=16','--master-addr=127.0.0.1','--master-port='+str(master),prepared['harness'],'--combine-version',mode,'--wave-fm',case['fm'],'--wave-tokens',str(case['wave_tokens']),'--wave-clos-owners',str(case['clos_owners']),'--tokens',str(bs),'--capacity','512','--hidden','3584','--topk','8','--experts','384','--seed','1','--warmup',str(settings['warmup']),'--iters',str(settings['iters']),'--perf-tail',str(settings['perf_tail']),'--clock-lead-us','2000000','--clock-interval-us','10000','--require-clock-alignment','--output',str(output)]
  command=prefix+shlex.join(args)
  log=root/(version+'-benchmark.log')
  with log.open('wb') as out:
   proc=subprocess.Popen(['bash','--noprofile','--norc','-c',command],cwd=root,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
   state['device_launch']=True;state['status']='RUNNING';state['active']=dict(version=version,pid=proc.pid,output=str(output));save()
   deadline=time.monotonic()+900
   while proc.poll() is None and time.monotonic()<deadline:time.sleep(2)
   if proc.poll() is None:
    state['status']='RUNNING_AFTER_BUDGET';state['runs'][version]=dict(status='RUNNING',pid=proc.pid);save();break
  state['active']=None
  state['runs'][version]=dict(exit_code=proc.returncode,status='EXITED',output=str(output),master_port=master,bootstrap_port=bootstrap,npu_port_base=base)
  state['post_occupancy']=occupancy()
  if proc.returncode:
   lines=log.read_text(errors='replace').splitlines()
   selected=[s[:500] for s in lines if any(x in s for x in ['RuntimeError:','AssertionError:','ValueError:','ImportError:','error:','Error:'])]
   state['runs'][version]['first_errors']=selected[:7] or [s[:300] for s in lines[-5:]]
   state['status']='FAIL';save();break
  case_files=list(output.glob('bs-*-rank-mean.json'));assert len(case_files)==1
  d=json.loads(case_files[0].read_text());assert d['bs']==bs and d['world']==16 and d['capacity']==512 and d['clock_quality']=='aligned'
  correct=list(output.glob('rank-*/bs-*-correctness.json'));assert len(correct)==16
  records=[json.loads(f.read_text()) for f in correct]
  assert all(r['correctness']=='PASS' and r['combine_version']==mode for r in records)
  if mode!='baseline':
   assert d['wave_fm']==case['fm'] and d['wave_tokens']==case['wave_tokens'] and d['wave_clos_owners']==case['clos_owners']
   assert all(r['wave_fm']==case['fm'] and r['wave_tokens']==case['wave_tokens'] and r['wave_clos_owners']==case['clos_owners'] for r in records)
  state['correctness'][version]=dict(status='EXACT_PASS',ranks=16,model_errors=[r.get('model_error') for r in records])
  state['results'][version]={k:d[k] for k in ['bs','capacity','combine_version','wave_fm','wave_tokens','wave_clos_owners','slow_mean_us','med_mean_us','slow_p99_us','mean_us','p50_us','clock_quality','route_sha256','samples']}
  save()
 else:state['status']='PASS' if len(state['results'])==len(CASES) else 'SUBSET_PASS'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save();report=summarize(state);report.update(bs=bs,device_launch=state['device_launch'],revision=prepared['revision'],baseline_reexecuted=False)
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
print(text)
sys.exit(0 if state['status'] in ('PASS','SUBSET_PASS') else 1)
