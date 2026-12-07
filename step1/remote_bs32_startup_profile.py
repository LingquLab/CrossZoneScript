"""One-seed Direct plain/diagnostic capture; isolated receipt and no replay after failure."""
import json,os,signal,subprocess,sys,time,statistics
from pathlib import Path
from health import check_cards_idle
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root'])
run=root/('bs32-startup-stage-profile-'+str(time.time_ns()));run.mkdir()
report=dict(root=str(root),run=str(run),revision=cfg['revision'],host=cfg['host'],cann=cfg['cann'])
try:
 cleanup=subprocess.run(['python3',str(root/'scripts/clear_devices_for_test.py')],capture_output=True,text=True,timeout=80)
 (run/'cleanup.json').write_text(cleanup.stdout);assert cleanup.returncode==0
 report['pre']=check_cards_idle();assert report['pre']['idle16'],'Device admission failed; no launch'
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+cfg['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
 env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='direct',DEEPEP_UBX_EP16_COMBINE_MODE='v1',DEEPEP_UBX_EP16_DIRECT_SEND_CORES='24',DEEPEP_UBX_EP16_DIRECT_SEND_WIRES='16',DEEPEP_UBX_EP16_DIRECT_FLAT_SEND='0',DEEPEP_UBX_EP16_DIRECT_EARLY_CREDIT='1',DEEPEP_UBX_EP16_DIRECT_ENTRY_READ='1',DEEPEP_UBX_EP16_DIRECT_REMOTE_FIRST='0',DEEPEP_UBX_EP16_DIRECT_VALIDATE_METADATA='0',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for key in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[key]=str(root/'jit-cache')
 cmd=[str(root/'runtime/bin/python'),str(root/'scripts/npu_bs32_startup_profile.py'),'--seed','1','--batches','32','--st-path',str(root/'source/tests/elastic/test_ep_low_latency.py'),'--work-dir',str(run/'traces'),'--out',str(run/'results.json'),'--master-port','29941','--shmem-endpoint','tcp://127.0.0.1:29942']
 with (run/'device.log').open('w') as log:
  p=subprocess.Popen(cmd,cwd=str(root),env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  report.update(status='RUNNING',owned_pgid=p.pid,device_launch=True);(run/'receipt.json').write_text(json.dumps(report,indent=2))
  try:rc=p.wait(timeout=900)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=8)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
   raise RuntimeError('Owned profiling group timed out; do not replay')
 report['device_exit_code']=rc
 if rc:
  lines=(run/'device.log').read_text(errors='replace').splitlines()
  report['first_errors']=[s[:220] for s in lines if any(k in s for k in ('error:','AssertionError','RuntimeError','TypeError','ValueError'))][:5]
 assert rc==0,'Worker failed; inspect saved device.log before continuation' 
 d=json.loads((run/'results.json').read_text());assert set(d)=={f'{m}_bs{bs}' for m in ('plain','diag') for bs in (32,)}
 columns=['plain_mean','diag_mean','plain_tail10','diag_tail10','plain_slow_rank','diag_slow_rank','envelope','last_send']
 send_fields=['init','entry_read','send','row_count','prefetch','credit','credit_calls','metadata','send_init','input_wait','wire_wait','drain','first_send_rel','last_send_rel','send_issue_span','help']
 recv_fields=['init','entry_read','recv','probe','empty_probe','reduce','clear','recv_init','first_flag_rel','first_ready_rel','last_raw_rel','response']
 report.update(columns=columns,send_fields=send_fields,recv_fields=recv_fields,stage_card='diag_slowest',stage_unit='us_except_credit_calls',row_order=['diag_slow_card_core_median','median_of_16_card_core_medians'],pipe_fields=['Vec','Scalar','MTE2','MTE3'],pipe_unit='raw_ratio',pipe_card='plain_slowest',cases={})
 for bs in (32,):
  plain=d[f'plain_bs{bs}'];diag=d[f'diag_bs{bs}'];plain_rank=plain['slow_rank'];rank=diag['slow_rank'];stages=diag['rank_stages'][rank]['stages']
  for case in (plain,diag):assert case['max_abs']==0 and case['clock_records_verified']==44800 and case['early_credit']==1 and case['entry_read']==1 and case['remote_first']==0
  def values(role,fields):
   slow=[round(stages['roles'][role].get(k,[0,0,0])[1],3) for k in fields]
   median=[round(statistics.median(x['stages']['roles'][role].get(k,[0,0,0])[1] for x in diag['rank_stages']),3) for k in fields]
   return [slow,median]
  pipes=plain['rank_stages'][plain_rank]['pipes']
  assert 0.7*stages['kernel10_us']<stages['envelope_us']<1.1*stages['kernel10_us'],'Cycle scale/envelope inconsistent with kernel time'
  report['cases'][str(bs)]=dict(kernel=[plain['slow_mean'],diag['slow_mean'],plain['tail10_slow_mean'],diag['tail10_slow_mean'],plain_rank,rank,round(stages['envelope_us'],3),round(stages['last_send_rel'],3)],send=values('send',send_fields),recv=values('recv',recv_fields),pipes=[pipes.get('aiv_'+x+'_ratio') for x in ('vec','scalar','mte2','mte3')],critical=stages['critical'],cycle_envelope_minus_kernel10_us=round(stages['envelope_us']-stages['kernel10_us'],3),core_triples={role:{k:stages['roles'][role][k] for k in fields} for role,fields in [('send',['init','entry_read','credit','send','drain','first_send_rel','last_send_rel']),('recv',['init','entry_read','recv','probe','empty_probe','reduce','clear','recv_init','last_raw_rel'])]})
 report.update(status='PASS',phase='complete')
except Exception as exc:report.update(status='FAIL',error=str(exc)[-300:])
(run/'receipt.json').write_text(json.dumps(report,indent=2))
report['post']=check_cards_idle()
if not report['post']['idle16']:report['status']='FAIL'
(run/'receipt.json').write_text(json.dumps(report,indent=2))
s=json.dumps(report,ensure_ascii=True,separators=(',',':'));assert len(s.encode())<3100;print(s)
sys.exit(0 if report['status']=='PASS' else 1)
