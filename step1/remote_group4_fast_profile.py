"""group4_fast plain/diagnostic role timing; read-only occupancy waits."""
import json,os,re,subprocess,sys,time,statistics
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('group4-fast-profile-'+str(time.time_ns()));run.mkdir()
deadline=time.monotonic()+1800
r=dict(status='RUNNING',run=str(run),revision=cfg['revision'],host=cfg['host'],cann=cfg['cann'],results={})
def save():(run/'receipt.json').write_text(json.dumps(r,indent=2))
def await_idle(label):
 # User instruction2026-12-07: observe occupancy only; never signal occupants.
 while True:
  state=check_cards_idle()
  (run/(label+'-admission.json')).write_text(json.dumps(state))
  if state['idle16']:
   if r.get('status')=='WAITING_FOR_IDLE':
    r['status']='RUNNING';r.pop('waiting_before',None);save()
   return state
  if state.get('ok')!=16:raise RuntimeError('Host health not ready; no next phase launched')
  r.setdefault('waited_before',{})[label]=dict(ok=state.get('ok'),busy=state.get('busy'))
  r.update(status='WAITING_FOR_IDLE',waiting_before=label);save()
  remaining=deadline-time.monotonic()
  if remaining<=30:raise RuntimeError('Admission wait budget ended; resume from saved state without replay')
  time.sleep(min(15,remaining-20))
def owned(label,args,env,timeout=800):
 r.update(phase=label,status='RUNNING');r.pop('waiting_before',None);save()
 remaining=deadline-time.monotonic();assert remaining>30,'Ablation time budget exhausted before launch'
 with (run/(label+'.log')).open('w') as f:
  p=subprocess.Popen([str(a) for a in args],env=env,cwd=root,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
  (run/'active.json').write_text(json.dumps(dict(label=label,pgid=p.pid)))
  try:rc=p.wait(timeout=min(timeout,remaining-15))
  except subprocess.TimeoutExpired:
   r.update(status='RUNNING_AFTER_TIMEOUT',owned_pgid=p.pid)
   save()
   raise RuntimeError('Owned worker still running; no signal sent; inspect status before continuation')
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
 await_idle('post_'+label)
try:
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+cfg['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
 env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='group4_fast',DEEPEP_UBX_EP16_COMBINE_MODE='v2',DEEPEP_UBX_EP16_GROUP4_FAST_FM_CORES='21',DEEPEP_UBX_EP16_COMBINE_META='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 r.update(pre=await_idle('pre'),fm_cores=21)
 out=run/'profile.json'
 owned('profile',[py,root/'scripts/npu_group4_fast_profile.py','--seed','1','--batches','32','64','128','--st-path',st,'--work-dir',run/'traces','--out',out,'--master-port','31121','--shmem-endpoint','tcp://127.0.0.1:31122'],env,1200)
 data=json.loads(out.read_text())
 assert set(data)=={f'{mode}_bs{bs}' for mode in ('plain','diag') for bs in (32,64,128)}
 fields={'fm':['send','metadata','member_issue','local_issue','send_drain'],
         'clos':['send','metadata','clos_issue','send_drain'],
         'partial':['partial_metadata','owner_prefetch','partial_total','partial_probe','partial_empty_probe','partial_reduce','partial_tasks'],
         'final':['final_total','final_probe','final_empty_probe','final_reduce','finish','state']}
 r.update(role_fields=fields,role_rows=['diag_slow_card_core_median','median_of_16_card_core_medians'],stage_unit='us_except_tasks',kernel_columns=['plain_mean','diag_mean','plain_tail10','diag_tail10','diag_slow_rank','diag_cycle_envelope'],cases={})
 for bs in (32,64,128):
  plain=data[f'plain_bs{bs}'];diag=data[f'diag_bs{bs}']
  for d in (plain,diag):assert d['clock_records_verified']==44800 and d['max_abs']==0 and d['fm_cores']==21
  rank=diag['slow_rank'];stages=diag['rank_stages'][rank]
  assert stages['generations'][1]-stages['generations'][0]==9
  assert 0.5*stages['kernel10_us']<stages['envelope_us']<1.15*stages['kernel10_us'],'Cycle envelope is inconsistent with profiler total'
  def values(role,names):
   slow=[round(stages['roles'][role][k][1],3) for k in names]
   median=[round(statistics.median(x['roles'][role][k][1] for x in diag['rank_stages']),3) for k in names]
   return [slow,median]
  pipes=plain['rank_stages'][plain['slow_rank']]['pipes']
  r['cases'][str(bs)]=dict(kernel=[plain['slow_mean'],diag['slow_mean'],plain['tail10_slow_mean'],diag['tail10_slow_mean'],rank,round(stages['envelope_us'],3)],roles={role:values(role,names) for role,names in fields.items()},role_finish_rel=[round(x,3) for x in stages['role_end_rel_us']],critical_core=stages['critical_core'],pipes=[pipes.get('aiv_'+k+'_ratio') for k in ('vec','scalar','mte2','mte3')])
 r['post']=await_idle('final');r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save();out=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
sys.exit(0 if r['status']=='PASS' else 1)
