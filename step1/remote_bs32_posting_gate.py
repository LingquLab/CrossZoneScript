"""Compare paired, first-single and immediate posting on qualified startup base; stop at first failed phase."""
import json,os,re,signal,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('bs32-posting-gate-'+str(time.time_ns()));run.mkdir()
deadline=time.monotonic()+1800
r=dict(status='RUNNING',run=str(run),revision=cfg['revision'],host=cfg['host'],cann=cfg['cann'],results={})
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
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='direct',DEEPEP_UBX_EP16_COMBINE_MODE='v1',DEEPEP_UBX_EP16_DIRECT_SEND_CORES='24',DEEPEP_UBX_EP16_COMBINE_META='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 py=root/'runtime/bin/python';st=root/'source/tests/elastic/test_ep_low_latency.py'
 r['pre']=clear('pre')
 modes={'paired':(16,0),'first_single':(16,1),'immediate':(16,2)}
 def config(label):
  wires,post_mode=modes[label]
  return dict(env,DEEPEP_UBX_EP16_DIRECT_SEND_WIRES=str(wires),DEEPEP_UBX_EP16_DIRECT_FLAT_SEND='0',DEEPEP_UBX_EP16_DIRECT_ENTRY_READ='1',DEEPEP_UBX_EP16_DIRECT_POST_MODE=str(post_mode),DEEPEP_UBX_EP16_DIRECT_EARLY_CREDIT='1',DEEPEP_UBX_EP16_DIRECT_REMOTE_FIRST='0')
 def verify(mode,phase):
  label='correctness_'+mode+'_'+phase;clear(label);output=run/(label+'.json')
  owned(label,[py,root/'scripts/npu_bs32_wire_verify.py','--phase',phase,'--out',output],config(mode),240 if phase=='smoke' else 800)
  d=json.loads(output.read_text());assert d['pass'] and d['ranks']==16 and len(d['cases'])==(4 if phase=='smoke' else 17)
  r[label]=dict(status='EXACT_PASS',cases=len(d['cases']));save()
 for mode in ('first_single','immediate'):
  verify(mode,'smoke');verify(mode,'full')
 r['columns']=['slow_mean','slow_p99','tail10_slow_mean'];r['modes']={k:dict(wires=v[0],post_mode=v[1]) for k,v in modes.items()}
 for mode in modes:
  label='clock_'+mode;clear(label);output=run/(label+'.json')
  owned(label,[py,root/'scripts/npu_bs32_posting_bench.py','--seed','1','--batches','32','--st-path',st,'--work-dir',run/(label+'-traces'),'--out',output,'--master-port','30511','--shmem-endpoint','tcp://127.0.0.1:30512'],config(mode))
  d=json.loads(output.read_text());assert set(d)=={'v1_bs32'}
  v=d['v1_bs32'];assert (v['send_wires'],v['post_mode'])==modes[mode] and v['entry_read']==1 and v['flat_send']==0 and v['max_abs']==0 and v['seed']==1 and v['early_credit']==1 and v['remote_first']==0
  r['results'][mode]=[v[k] for k in r['columns']];save()
 r['best']=min(r['results'],key=lambda m:r['results'][m][0])
 r.update(status='PASS',phase='complete')
except Exception as exc:r.update(status='FAIL',error=str(exc)[-240:])
r['post']=check_cards_idle()
if not r['post']['idle16']:r['status']='FAIL'
save();out=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(out.encode())<3100;print(out)
