"""Controlled link classes using the existing diagnostic wheel; no rebuild."""
import json,os,signal,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root'])
run=root/('dual-link-profile-'+str(time.time_ns()));run.mkdir()
report=dict(root=str(root),run=str(run),revision=cfg['revision'],host=cfg['host'],cann=cfg['cann'],instrumented=True,cases={})
try:
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+cfg['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
 env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='direct',DEEPEP_UBX_EP16_COMBINE_MODE='v1',DEEPEP_UBX_EP16_DIRECT_SEND_CORES='24',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for key in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[key]=str(root/'jit-cache')
 report['kernel_columns']=['mean','p99','envelope']
 report['send_fields']=['send','drain','first_send_rel','last_send_rel','send_issue_span','credit']
 report['recv_fields']=['recv','empty_probe','first_flag_rel','first_ready_rel','last_raw_rel','reduce']
 for pattern,delta,batches in [("xor",3,[32,128]),("pair23",3,[32,128]),("pair67",6,[32,128])]:
  for attempt in range(2):
   cleanup=subprocess.run([str(root/'runtime/bin/python'),str(root/'scripts/clear_devices_for_test.py')],capture_output=True,text=True,timeout=80)
   (run/f'cleanup_{pattern}_{delta}_try{attempt+1}.stdout.log').write_text(cleanup.stdout);(run/f'cleanup_{pattern}_{delta}_try{attempt+1}.stderr.log').write_text(cleanup.stderr)
   assert cleanup.returncode==0,'Device cleanup/admission failed'
   pre=check_cards_idle();assert pre['idle16'],'Device admission changed'
   label=(('xor'+str(delta)) if pattern=='xor' else pattern)+'_try'+str(attempt+1);output=run/(label+'.json')
   cmd=[str(root/'runtime/bin/python'),str(root/'scripts/npu_dual_link_profile.py'),'--seed','1','--link-xor',str(delta),'--link-pattern',pattern,'--batches',*[str(b) for b in batches],'--st-path',str(root/'source/tests/elastic/test_ep_low_latency.py'),'--work-dir',str(run/label),'--out',str(output),'--master-port','29971','--shmem-endpoint','tcp://127.0.0.1:29972']
   with (run/(label+'.log')).open('w') as log:
    p=subprocess.Popen(cmd,cwd=str(root),env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    report.update(status='RUNNING',active=label,owned_pgid=p.pid);(run/'receipt.json').write_text(json.dumps(report,indent=2))
    try:rc=p.wait(timeout=600)
    except subprocess.TimeoutExpired:
     os.killpg(p.pid,signal.SIGTERM)
     try:p.wait(timeout=8)
     except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
     raise RuntimeError('Owned link-profile group timed out; no replay')
   assert rc==0,'Link profile worker failed: '+label
   d=json.loads(output.read_text());assert set(d)=={'diag_bs'+str(b) for b in batches}
   for bs in batches:
    case=d['diag_bs'+str(bs)];rank=case['slow_rank'];record=case['rank_stages'][rank]['stages']
    report['cases'][label+'_bs'+str(bs)]={'rank':rank,'kernel':[case['slow_mean'],case['slow_p99'],round(record['envelope_us'],3)],'send_med':[round(record['roles']['send'].get(k,[0,0,0])[1],3) for k in report['send_fields']],'recv_med':[round(record['roles']['recv'].get(k,[0,0,0])[1],3) for k in report['recv_fields']]}
   report['post_'+label]=check_cards_idle()
   (run/'receipt.json').write_text(json.dumps(report,indent=2))
   if report['post_'+label]['idle16']:break
   assert attempt==0,'Second post-link isolation gate failed: '+label
 report['status']='PASS'
except Exception as exc:report.update(status='FAIL',error=str(exc)[-250:])
(run/'receipt.json').write_text(json.dumps(report,indent=2))
compact={k:v for k,v in report.items() if k not in ('cases','active','owned_pgid')}
compact['case_layout']=['rank','kernel','send_med','recv_med']
compact['cases']={k:[v['rank'],v['kernel'],v['send_med'],v['recv_med']] for k,v in report['cases'].items()}
s=json.dumps(compact,ensure_ascii=True,separators=(',',':'));assert len(s.encode())<3000;print(s)
raise SystemExit(0 if report['status']=='PASS' else 1)
