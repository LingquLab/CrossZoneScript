"""One-seed topology gate; read-only admission, fresh artifacts, no signals/replay."""
import json, os, subprocess, sys, time
from pathlib import Path
from health import check_cards_idle
root=Path(sys.argv[1]); root.mkdir(exist_ok=False)
base=Path('/root/deepep-build-validation/ubx-ep16-combine-bs32-startup-profile-47b1a54-host81-v1')
cfg=json.loads((base/'config.json').read_text())
assert cfg['host']=='90.90.93.81' and cfg['revision']=='47b1a54a2e70c6d144d2452476fcc1b87ab50c52'
assert cfg['cann']=='/usr/local/Ascend/cann-9.3.0'
limit=time.monotonic()+1800
r=dict(status='RUNNING',host=cfg['host'],revision=cfg['revision'],cann=cfg['cann'],run=str(root),seed=1,batch=128,results={},device_launch=False)
def save(): (root/'receipt.json').write_text(json.dumps(r,indent=2))
def idle(label):
 while True:
  s=check_cards_idle(); (root/(label+'-admission.json')).write_text(json.dumps(s))
  if s['idle16']:
   r.update(status='RUNNING');r.pop('waiting_before',None);save();return s
  if s.get('ok')!=16:raise RuntimeError('Host health not ready; no next launch')
  r.setdefault('waited_before',{})[label]=dict(ok=s['ok'],busy=s.get('busy'))
  r.update(status='WAITING_FOR_IDLE',waiting_before=label);save()
  if time.monotonic()+30>=limit:raise RuntimeError('Wait budget ended; inspect saved state without replay')
  time.sleep(15)
try:
 r['pre']=idle('pre')
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+cfg['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
 env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_META='1',DEEPEP_UBX_EP16_COMBINE_PATH='direct',DEEPEP_UBX_EP16_COMBINE_MODE='v1',DEEPEP_UBX_EP16_DIRECT_SEND_CORES='24',DEEPEP_UBX_EP16_DIRECT_SEND_WIRES='16',DEEPEP_UBX_EP16_DIRECT_FLAT_SEND='0',DEEPEP_UBX_EP16_DIRECT_EARLY_CREDIT='0',DEEPEP_UBX_EP16_DIRECT_ENTRY_READ='0',DEEPEP_UBX_EP16_DIRECT_REMOTE_FIRST='0',DEEPEP_UBX_EP16_DIRECT_VALIDATE_METADATA='0',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 r['columns']=['slow_mean_us','slow_p99_us','tail10_slow_mean_us','wire_GBps_kernel_scope']
 for n,(label,pattern,xor) in enumerate([('xor1','xor',1),('xor4','xor',4),('pair46','pair46',4)]):
  idle('pre_'+label);r.update(phase=label);save()
  out=root/(label+'.json')
  cmd=[str(base/'runtime/bin/python'),str(Path(__file__).with_name('npu_plane8_m0.py')),'--seed','1','--batches','128','--link-pattern',pattern,'--link-xor',str(xor),'--st-path',str(base/'source/tests/elastic/test_ep_low_latency.py'),'--work-dir',str(root/(label+'-traces')),'--out',str(out),'--master-port',str(30721+2*n),'--shmem-endpoint','tcp://127.0.0.1:'+str(30722+2*n)]
  remaining=limit-time.monotonic();assert remaining>60,'Budget exhausted before launch'
  with (root/(label+'.log')).open('w') as log:
   p=subprocess.Popen(cmd,env=env,cwd=root,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
   r.update(device_launch=True,owned_pgid=p.pid);save()
   (root/'active.json').write_text(json.dumps(dict(label=label,pgid=p.pid)))
   try: rc=p.wait(timeout=min(600,remaining-20))
   except subprocess.TimeoutExpired:
    r.update(status='RUNNING_AFTER_TIMEOUT');save();raise RuntimeError('Worker still running; no signal sent')
  r['device_exit_code']=rc;save();assert rc==0,'Worker failed; inspect saved log before continuation'
  d=json.loads(out.read_text());assert set(d)=={'plain_bs128'}
  v=d['plain_bs128'];assert v['max_abs']==0 and v['clock_records_verified']==44800 and v['seed']==1
  r['results'][label]=[v['slow_mean'],v['slow_p99'],v['tail10_slow_mean'],round(128*8*7680/(v['slow_mean']*1000),2)];save()
  idle('post_'+label)
 r['post']=idle('final');r.update(status='PASS',phase='complete')
except Exception as e:
 if r['status'] not in ('WAITING_FOR_IDLE','RUNNING_AFTER_TIMEOUT'):r['status']='FAIL'
 r['error']=str(e)[-240:]
if 'post' not in r:r['post']=check_cards_idle()
save();s=json.dumps(r,ensure_ascii=True,separators=(',',':'));assert len(s.encode())<3000;print(s)
sys.exit(0 if r['status']=='PASS' else 1)
