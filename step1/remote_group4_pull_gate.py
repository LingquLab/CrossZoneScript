"""Compare push with local-staged MTE2 pull; never replay a failed owned phase."""
import json,os,re,signal,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('group4-pull-gate-'+str(time.time_ns()));run.mkdir()
deadline=time.monotonic()+1800
r=dict(status='RUNNING',run=str(run),revision=cfg['revision'],host=cfg['host'],cann=cfg['cann'],model_accuracy_status='UNASSESSED',results={})
def save():(run/'receipt.json').write_text(json.dumps(r,indent=2))
def clear(label):
 p=subprocess.run(['python3',str(root/'scripts/clear_devices_for_test.py')],capture_output=True,text=True,timeout=80)
 (run/(label+'-cleanup.json')).write_text(p.stdout);assert p.returncode==0,'Device cleanup failed'
 d=json.loads(p.stdout);assert d['post']['idle16'];return d['post']
def owned(label,args,env,timeout=800):
 r['phase']=label;save()
 remaining=deadline-time.monotonic();assert remaining>30,'Ablation time budget exhausted before launch'
 with (run/(label+'.log')).open('w') as f:
  p=subprocess.Popen([str(a) for a in args],env=env,cwd=root,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
  (run/'active.json').write_text(json.dumps(dict(label=label,pgid=p.pid)))
  try:rc=p.wait(timeout=min(timeout,remaining-15))
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=8)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
   raise RuntimeError('Owned phase timed out: '+label)
 r['device_exit_code']=rc
 if rc:
  lines=(run/(label+'.log')).read_text(errors='replace').splitlines()
  selected=[s[:200] for s in lines if re.search('error:|AssertionError|RuntimeError|ValueError|TypeError',s)][:4]
  hits=[i for i,s in enumerate(lines) if 'terminated with the following error' in s]
  if hits:selected += [s[:160] for s in lines[hits[-1]:][-14:]]
  r['first_errors']=[]
  for s in selected:
   if len(json.dumps(r['first_errors']+[s]).encode())>1300:break
   r['first_errors'].append(s)
 assert rc==0,'Phase failed; preserve saved evidence: '+label
 assert check_cards_idle()['idle16'],'Post-phase occupancy/health changed: '+label
try:
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+cfg['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
 env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='group4',DEEPEP_UBX_EP16_COMBINE_MODE='v2',DEEPEP_UBX_EP16_DIRECT_SEND_CORES='24',DEEPEP_UBX_EP16_COMBINE_META='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 r['pre']=clear('pre')
 def verify(mask,phase):
  label='correctness_mask'+str(mask)+'_'+phase;clear(label);output=run/(label+'.json')
  owned(label,[py,root/'scripts/npu_group4_verify.py','--phase',phase,'--out',output],dict(env,DEEPEP_UBX_EP16_GROUP4_OPT_MASK=str(mask)),240 if phase=='smoke' else 800)
  d=json.loads(output.read_text());assert d['pass'] and d['ranks']==16 and len(d['cases'])==(4 if phase=='smoke' else 21)
  r[label]=dict(status='PROTOCOL_PASS',cases=len(d['cases']));save()
 verify(5,'smoke');verify(5,'full')
 r['columns']=['slow_mean','slow_p99','tail10_slow_mean'];r['masks']={'1':'push_six_slots','5':'staged_pull_six_slots','7':'staged_pull_cached_final'}
 for mask in (1,5,7):
  label='clock_mask'+str(mask);clear(label);output=run/(label+'.json')
  owned(label,[py,root/'scripts/npu_group4_ablation.py','--seed','1','--batches','64','128','--st-path',st,'--work-dir',run/(label+'-traces'),'--out',output,'--master-port','30511','--shmem-endpoint','tcp://127.0.0.1:30512'],dict(env,DEEPEP_UBX_EP16_GROUP4_OPT_MASK=str(mask)))
  d=json.loads(output.read_text());assert set(d)=={'v2_bs64','v2_bs128'} and all(v['group4_opt_mask']==mask and v['protocol_max_abs']==0 for v in d.values())
  r['results'][str(mask)]={case:[v[k] for k in r['columns']] for case,v in d.items()};save()
 r['best_by_bs']={bs:min(r['results'],key=lambda m:r['results'][m][bs][0]) for bs in ('v2_bs64','v2_bs128')}
 for mask in sorted({int(m) for m in r['best_by_bs'].values()}-{1,5}):verify(mask,'full')
 r.update(status='PASS',phase='complete')
except Exception as exc:r.update(status='FAIL',error=str(exc)[-240:])
r['post']=check_cards_idle()
if not r['post']['idle16']:r['status']='FAIL'
save();out=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
