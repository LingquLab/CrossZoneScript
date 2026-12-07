"""pair2_strict plain/diagnostic role timing; read-only occupancy waits."""
import json,os,re,subprocess,sys,time,statistics
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
scripts=Path(__file__).resolve().parent
run=root/('pair2-control-resume-'+str(time.time_ns()));run.mkdir()
deadline=time.monotonic()+2400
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
 r.update(pre=await_idle('pre'),fm_cores=16,dispatch_reexecuted=False,model_accuracy_status='UNASSESSED')
 assert cfg['revision']=='6ed95cb1acbf4e342bbfabbd8e02d6ca0095242b'
 previous=root/'pair2-control-gate-1796632271373883243'
 receipt=json.loads((previous/'receipt.json').read_text())
 assert receipt['status']=='FAIL' and receipt['phase']=='clock_mask3'
 active=json.loads((previous/'active.json').read_text())
 pid=active.get('pgid',0)
 if pid and Path('/proc/'+str(pid)).exists():
  assert str(root) not in Path('/proc/'+str(pid)+'/cmdline').read_bytes().decode(errors='replace'),'Previous owned worker still active; no replay'
 for name in ('correctness_smoke','correctness_full'):
  assert receipt[name]['status']=='EXACT_PASS'
  r[name]=receipt[name]
 assert set(receipt['results'])=={'0','1','2'}
 r.update(results=receipt['results'],previous_receipt=str(previous/'receipt.json'),build_reexecuted=False,correctness_reexecuted=False)
 r['columns']=['slow_mean','med_mean','slow_p99','tail10_slow_mean']
 partial=json.loads((previous/'clock_mask3.json').read_text())
 assert set(partial)=={'v2_bs32'}
 done=partial['v2_bs32'];assert done['control_mask']==3 and done['max_abs']==0 and done['clock_records_verified']==44800
 r['results']['3']={'v2_bs32':[done[k] for k in r['columns']]}
 env['DEEPEP_UBX_EP16_PAIR2_STRICT_CONTROL_MASK']='3'
 label='clock_mask3_tail';await_idle(label);out=run/(label+'.json')
 owned(label,[py,scripts/'npu_pair2_control_bench.py','--seed','1','--batches','64','128','--clock-align-lead-us','2000000','--st-path',st,'--work-dir',run/(label+'-traces'),'--out',out,'--master-port','31421','--shmem-endpoint','tcp://127.0.0.1:31422'],env,900)
 d=json.loads(out.read_text());assert set(d)=={'v2_bs64','v2_bs128'}
 for case,v in d.items():
  assert v['control_mask']==3 and v['clock_align_lead_us']==2000000 and v['seed']==1 and v['fm_cores']==16 and v['max_abs']==0 and v['clock_records_verified']==44800
  r['results']['3'][case]=[v[k] for k in r['columns']]
 r['clock_align_lead_us']=dict(completed=1000000,resumed=2000000);save()
 await_idle('profile3');out=run/'profile.json'
 owned('profile3',[py,scripts/'npu_pair2_control_profile.py','--seed','1','--batches','32','64','128','--clock-align-lead-us','2000000','--st-path',st,'--work-dir',run/'profile3-traces','--out',out,'--master-port','31431','--shmem-endpoint','tcp://127.0.0.1:31432'],env,1200)
 data=json.loads(out.read_text())
 assert set(data)=={f'{mode}_bs{bs}' for mode in ('plain','diag') for bs in (32,64,128)}
 r['profile_columns']=['plain_mean','diag_mean','diag_envelope','publish_us','frames','partial_total','control_us','control_calls','body_reads','partial_tasks']
 r['profile']={}
 for bs in (32,64,128):
  plain=data[f'plain_bs{bs}'];diag=data[f'diag_bs{bs}']
  for d in (plain,diag):assert d['control_mask']==3 and d['clock_records_verified']==44800 and d['max_abs']==0
  rank=diag['slow_rank'];stages=diag['rank_stages'][rank]
  assert .5*stages['kernel10_us']<stages['envelope_us']<1.15*stages['kernel10_us']
  roles=stages['roles'];part=roles['partial'];pub=roles['publishers']
  r['profile'][str(bs)]=[plain['slow_mean'],diag['slow_mean'],round(stages['envelope_us'],3),round(pub['control_publish'][1],3),pub['control_frames'][1],round(part['partial_total'][1],3),round(part['control_poll'][1],3),part['control_poll_calls'][1],part['control_body_reads'][1],part['partial_tasks'][1]]
 r['best_by_bs']={case:min(r['results'],key=lambda m:r['results'][m][case][0]) for case in ('v2_bs32','v2_bs64','v2_bs128')}
 r['post']=await_idle('final');r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save();out=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
sys.exit(0 if r['status']=='PASS' else 1)
