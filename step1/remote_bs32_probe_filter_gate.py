"""Compare full polling and negative-only coarse filter on qualified startup base; stop at first failed phase."""
import json,os,re,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('bs32-probe-filter-gate-'+str(time.time_ns()));run.mkdir()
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
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='direct',DEEPEP_UBX_EP16_COMBINE_MODE='v1',DEEPEP_UBX_EP16_DIRECT_SEND_CORES='24',DEEPEP_UBX_EP16_COMBINE_META='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 r['pre']=await_idle('pre')
 modes={'full':(16,0),'filtered':(16,1)}
 def config(label):
  wires,probe_filter=modes[label]
  return dict(env,DEEPEP_UBX_EP16_DIRECT_SEND_WIRES=str(wires),DEEPEP_UBX_EP16_DIRECT_FLAT_SEND='0',DEEPEP_UBX_EP16_DIRECT_ENTRY_READ='1',DEEPEP_UBX_EP16_DIRECT_PROBE_FILTER=str(probe_filter),DEEPEP_UBX_EP16_DIRECT_EARLY_CREDIT='1',DEEPEP_UBX_EP16_DIRECT_REMOTE_FIRST='0')
 def verify(mode,phase):
  label='correctness_'+mode+'_'+phase;await_idle(label);output=run/(label+'.json')
  owned(label,[py,root/'scripts/npu_bs32_wire_verify.py','--phase',phase,'--out',output],config(mode),240 if phase=='smoke' else 800)
  d=json.loads(output.read_text());assert d['pass'] and d['ranks']==16 and len(d['cases'])==(4 if phase=='smoke' else 17)
  r[label]=dict(status='EXACT_PASS',cases=len(d['cases']));save()
 verify('filtered','smoke');verify('filtered','full')
 r['columns']=['slow_mean','slow_p99','tail10_slow_mean'];r['modes']={k:dict(wires=v[0],probe_filter=v[1]) for k,v in modes.items()}
 for mode in modes:
  label='clock_'+mode;await_idle(label);output=run/(label+'.json')
  owned(label,[py,root/'scripts/npu_bs32_probe_filter_bench.py','--seed','1','--batches','32','--st-path',st,'--work-dir',run/(label+'-traces'),'--out',output,'--master-port','30511','--shmem-endpoint','tcp://127.0.0.1:30512'],config(mode))
  d=json.loads(output.read_text());assert set(d)=={'v1_bs32'}
  v=d['v1_bs32'];assert (v['send_wires'],v['probe_filter'])==modes[mode] and v['entry_read']==1 and v['flat_send']==0 and v['max_abs']==0 and v['seed']==1 and v['early_credit']==1 and v['remote_first']==0
  r['results'][mode]=[v[k] for k in r['columns']];save()
 r['best']=min(r['results'],key=lambda m:r['results'][m][0])
 changed=[label for label in r.get('waited_before',{}) if label.startswith('post_clock_')]
 if changed:r['performance_post_occupancy_changed']=changed
 r['post']=await_idle('final')
 r.update(status='PASS',phase='complete')
except Exception as exc:
 if r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(exc)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
if not r['post']['idle16'] and r.get('status') not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
save();out=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
