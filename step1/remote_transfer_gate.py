"""One-seed startup 24/28 split and matched push/pull gate on isolated host81."""
import json,os,re,signal,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root'])
assert cfg['host']=='90.90.93.81'
run=root/('startup-transfer-gate-'+str(time.time_ns()));run.mkdir()
r=dict(status='RUNNING',root=str(root),run=str(run),revision=cfg['revision'],host=cfg['host'],cann=cfg['cann'],cases={})
def save(): (run/'receipt.json').write_text(json.dumps(r,indent=2))
def clear(label):
 p=subprocess.run(['python3',str(root/'scripts/clear_devices_for_test.py')],capture_output=True,text=True,timeout=80)
 (run/(label+'-cleanup.json')).write_text(p.stdout);assert p.returncode==0,'Device cleanup failed'
 d=json.loads(p.stdout);assert d['post']['idle16'];return d['post']
def owned(label,args,env,timeout=700,wrapper=False):
 r['phase']=label;save()
 with (run/(label+'.log')).open('w') as f:
  p=subprocess.Popen([str(a) for a in args],env=env,cwd=root,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
  (run/'active.json').write_text(json.dumps(dict(label=label,pgid=p.pid)))
  try:rc=p.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=8)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
   raise RuntimeError('Owned phase timeout: '+label)
 if rc:
  text=(run/(label+'.log')).read_text(errors='replace')
  r['first_errors']=[s[:240] for s in text.splitlines() if re.search('error:|AssertionError|RuntimeError|ValueError',s)][:3]
 assert rc==0 or wrapper,'Phase failed: '+label
 assert check_cards_idle()['idle16'],'Post-phase occupancy/health changed: '+label
try:
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+cfg['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
 env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='direct',DEEPEP_UBX_EP16_COMBINE_MODE='v1',DEEPEP_UBX_EP16_DIRECT_SEND_CORES='24',DEEPEP_UBX_EP16_COMBINE_META='1',DEEPEP_UBX_EP16_DIRECT_TRANSFER_PROBE='0',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 r['pre']=clear('pre')
 for validation in ('0','1'):
  label='correctness_debug'+validation;clear(label)
  owned(label,['python3',root/'scripts/remote_device.py',root/'config.json','full'],dict(env,DEEPEP_UBX_EP16_DIRECT_VALIDATE_METADATA=validation),wrapper=True)
  checks=sorted(root.glob('full-*/receipt.json'));d=json.loads(checks[-1].read_text())
  assert d.get('device_exit_code')==0 and d.get('case_count')==21 and d['post']['idle16']
  r[label]=dict(case_count=d['case_count'],status=d['status']);save()
 py=root/'runtime/bin/python';stpath=root/'source/tests/elastic/test_ep_low_latency.py'
 for cores in (24,28):
  label='startup_c'+str(cores);clear(label);output=run/(label+'.json')
  owned(label,[py,root/'scripts/npu_bench.py','--seed','1','--batches','32','64','128','--st-path',stpath,'--work-dir',run/label,'--out',output,'--master-port','30211','--shmem-endpoint','tcp://127.0.0.1:30212'],dict(env,DEEPEP_UBX_EP16_DIRECT_SEND_CORES=str(cores)))
  d=json.loads(output.read_text());assert set(d)=={'v1_bs32','v1_bs64','v1_bs128'}
  r['cases'][label]={case:[v[k] for k in ('slow_mean','slow_p99','tail10_slow_mean')] for case,v in d.items()};save()
 label='matched_transfer';clear(label);output=run/(label+'.json')
 owned(label,[py,root/'scripts/npu_transfer_probe.py','--seed','1','--batches','32','128','--st-path',stpath,'--work-dir',run/label,'--out',output,'--master-port','30221','--shmem-endpoint','tcp://127.0.0.1:30222'],env,timeout=1200)
 d=json.loads(output.read_text());assert len(d)==16
 r['transfer_columns']=['slow_mean_us','slow_p99_us','completed_GBps']
 r['transfer']={case:[v['slow_mean'],v['slow_p99'],v['effective_GBps']] for case,v in d.items()}
 r.update(status='PASS',phase='complete')
except Exception as exc:r.update(status='FAIL',error=str(exc)[-220:])
r['post']=check_cards_idle()
if not r['post']['idle16']:r['status']='FAIL'
save();compact={k:v for k,v in r.items() if k!='root'};text=json.dumps(compact,ensure_ascii=True,separators=(',',':'));assert len(text.encode())<3100;print(text)
