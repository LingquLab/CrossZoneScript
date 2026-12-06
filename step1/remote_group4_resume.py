"""Group4 target-compile/correctness before any timing; model accuracy unassessed."""
import json,os,re,signal,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root'])
assert cfg['host']=='90.90.93.81'
run=root/('group4-resume-'+str(time.time_ns()));run.mkdir()
r=dict(status='RUNNING',run=str(run),revision=cfg['revision'],host=cfg['host'],cann=cfg['cann'],model_accuracy_status='UNASSESSED')
def save():(run/'receipt.json').write_text(json.dumps(r,indent=2))
def clear(label):
 p=subprocess.run(['python3',str(root/'scripts/clear_devices_for_test.py')],capture_output=True,text=True,timeout=80)
 (run/(label+'-cleanup.json')).write_text(p.stdout);assert p.returncode==0,'Device admission/cleanup failed'
 d=json.loads(p.stdout);assert d['post']['idle16'];return d['post']
def owned(label,args,env,timeout=700):
 r['phase']=label;save()
 with (run/(label+'.log')).open('w') as f:
  p=subprocess.Popen([str(a) for a in args],env=env,cwd=root,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
  (run/'active.json').write_text(json.dumps(dict(label=label,pgid=p.pid)))
  try:rc=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=8)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
   raise RuntimeError('Owned phase timed out: '+label)
 r['device_exit_code']=rc
 if rc:
  text=(run/(label+'.log')).read_text(errors='replace')
  r['first_errors']=[s[:240] for s in text.splitlines() if re.search('error:|AssertionError|RuntimeError|ValueError',s)][:5]
 assert rc==0,'Phase failed: '+label+'; preserve first error, do not replay'
 assert check_cards_idle()['idle16'],'Post-phase occupancy/health changed: '+label
try:
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+cfg['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
 env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='group4',DEEPEP_UBX_EP16_COMBINE_MODE='v2',DEEPEP_UBX_EP16_DIRECT_SEND_CORES='24',DEEPEP_UBX_EP16_COMBINE_META='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 r['pre']=clear('pre')
 previous=root/'group4-gate-1796588456388420559'/'receipt.json'
 evidence=json.loads(previous.read_text())
 assert evidence['revision']==cfg['revision'] and evidence['smoke']['cases']==4 and evidence['full']['cases']==21
 assert evidence['smoke']['status']=='PROTOCOL_PASS' and evidence['full']['status']=='PROTOCOL_PASS'
 r['previous_protocol_evidence']=str(previous)
 r['smoke']=evidence['smoke'];r['full']=evidence['full'];save()
 clear('combine-clock');output=run/'combine-clock.json'
 owned('combine-clock',[py,root/'scripts/npu_group4_bench_resume.py','--seed','1','--batches','64','128','--st-path',st,'--work-dir',run/'combine-traces','--out',output,'--master-port','30311','--shmem-endpoint','tcp://127.0.0.1:30312'],env)
 d=json.loads(output.read_text());assert set(d)=={'v2_bs64','v2_bs128'}
 r['combine_columns']=['slow_mean','slow_p99','tail10_slow_mean'];r['combine']={};r['model_error']={};r['route_predictions']={}
 for case,v in d.items():
  assert v['protocol_max_abs']==0
  r['combine'][case]=[v[k] for k in r['combine_columns']]
  metrics=v['model_error_by_rank']
  r['model_error'][case]=dict(max_abs=max(x['abs_error'][-1] for x in metrics),max_relative_nonzero=max(x['relative_error_nonzero_reference'][-1] if x['relative_error_nonzero_reference'] else 0 for x in metrics),min_cosine=min(x['minimum_token_cosine'] for x in metrics),max_normalized_l2=max(x['normalized_l2'] or 0 for x in metrics))
  plans=v['route_plan_by_rank'];r['route_predictions'][case]={k:sum(x[k] for x in plans) for k in ('raw_cross_group_packets','group4_cross_group_packets','group4_fm_packets')}
 r['route_predictions']['scope']='16_ranks_total_routing_predictions_not_transport_counters';save()
 common=[py,st,'--backend','rdma','--num-processes','16','--num-nodes','1','--num-tokens','32','64','128','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--do-cpu-sync','0','--seed','1','--route','normal','--correctness-repeats','1','--master-addr','127.0.0.1','--dispatch-only','--clock-align','--clock-align-mode','graph','--clock-align-replays','1','--clock-align-lead-us','1000000','--clock-align-interval-us','1000','--clock-align-calibration-windows','3','--clock-align-calibration-gap-secs','1.0','--warmup','4','--num-iters','50','--perf-tail','50']
 for path,port in [('direct',30321),('group4',30331)]:
  label='dispatch_'+path;clear(label);output=run/(label+'.json')
  owned(label,common+['--master-port',str(port),'--shmem-ip-port','tcp://127.0.0.1:'+str(port+1),'--output-dir',run/(label+'-traces'),'--run-name',label,'--output',output],dict(env,DEEPEP_UBX_EP16_COMBINE_PATH=path))
  d=json.loads(output.read_text());values={}
  for case in d['results']:
   v=case['dispatch'];means=[x['mean_us'] for x in v['ranks']];values['bs'+str(case['config']['B'])]=round(v.get('slowest_rank_mean_us',max(means)),2)
  assert set(values)=={'bs32','bs64','bs128'};r[label]=values;save()
 r.update(status='PASS',phase='complete')
except Exception as exc:r.update(status='FAIL',error=str(exc)[-240:])
r['post']=check_cards_idle()
if not r['post']['idle16']:r['status']='FAIL'
save();out=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3000;print(out)
