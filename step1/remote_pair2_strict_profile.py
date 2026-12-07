"""pair2_strict plain/diagnostic role timing; read-only occupancy waits."""
import json,os,re,subprocess,sys,time,statistics
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('pair2-strict-profile-'+str(time.time_ns()));run.mkdir()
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
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='pair2_strict',DEEPEP_UBX_EP16_COMBINE_MODE='v2',DEEPEP_UBX_EP16_PAIR2_STRICT_FM_CORES='16',DEEPEP_UBX_EP16_COMBINE_META='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 from pair2_strict_profile_analysis import pipes
 original=Path('/root/deepep-build-validation/ubx-ep16-pair2-strict-11f0249-host81-v1/pair2-strict-gate-1796628341641812296/combine-traces')
 original_metrics=json.loads((original.parent/'combine.json').read_text())
 existing={}
 for bs in (32,64,128):
  oldrank=original_metrics['v2_bs'+str(bs)]['slow_rank']
  values=pipes(original/('v2_bs'+str(bs))/('rank_%03d'%oldrank))
  existing[str(bs)]=[values.get('aiv_'+k+'_ratio') for k in ('vec','scalar','mte2','mte3')]
 r.update(existing_plain_pipes=existing,pipe_order=['Vec','Scalar','MTE2','MTE3'],pre=await_idle('pre'),fm_cores=16)
 out=run/'profile.json'
 owned('profile',[py,root/'scripts/npu_pair2_strict_profile.py','--seed','1','--batches','32','64','128','--st-path',st,'--work-dir',run/'traces','--out',out,'--master-port','31121','--shmem-endpoint','tcp://127.0.0.1:31122'],env,1200)
 data=json.loads(out.read_text())
 assert set(data)=={f'{mode}_bs{bs}' for mode in ('plain','diag') for bs in (32,64,128)}
 fields={'publishers':['control_publish','control_frames'],
         'fm':['metadata','send','send_drain'],
         'clos':['metadata','send','send_drain'],
         'partial':['partial_metadata','partial_total','control_poll','control_empty','control_body','owner_prefetch','partial_probe','partial_empty_probe','partial_reduce','forward','control_poll_calls','control_body_reads','partial_tasks'],
         'final':['final_total','final_probe','final_empty_probe','final_reduce','finish','state']}
 r.update(role_fields=fields,stage_unit='us_except_counts',role_stat='diag_slow_card_core_median',kernel_columns=['plain_mean','diag_mean','plain_tail10','diag_tail10','diag_slow_rank','diag_cycle_envelope'],cases={})
 full={}
 for bs in (32,64,128):
  plain=data[f'plain_bs{bs}'];diag=data[f'diag_bs{bs}']
  for d in (plain,diag):assert d['clock_records_verified']==44800 and d['max_abs']==0 and d['fm_cores']==16
  rank=diag['slow_rank'];stages=diag['rank_stages'][rank]
  assert stages['generations'][1]-stages['generations'][0]==9
  assert 0.5*stages['kernel10_us']<stages['envelope_us']<1.15*stages['kernel10_us'],'Cycle envelope inconsistent with profiler total'
  roles={role:[round(stages['roles'][role][k][1],3) for k in names] for role,names in fields.items()}
  pipes=plain['rank_stages'][plain['slow_rank']]['pipes']
  r['cases'][str(bs)]=dict(kernel=[plain['slow_mean'],diag['slow_mean'],plain['tail10_slow_mean'],diag['tail10_slow_mean'],rank,round(stages['envelope_us'],3)],roles=roles,finish=[round(x,3) for x in stages['role_end_rel_us']],pipes=[pipes.get('aiv_'+k+'_ratio') for k in ('vec','scalar','mte2','mte3')])
  full[str(bs)]=dict(slow_rank=rank,slow_card=stages,rank_stages=diag['rank_stages'])
 (run/'full-stages.json').write_text(json.dumps(full,indent=2))
 r['post']=await_idle('final');r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save();out=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
sys.exit(0 if r['status']=='PASS' else 1)
