"""Fresh matched plain/diag capture; report role medians, preserve full triples."""
import json,os,re,signal,statistics as st,subprocess,sys,time
from pathlib import Path
from health import check_cards_idle
from group4_profile_analysis import pipes
cfg=json.loads(Path(sys.argv[1]).read_text());root=Path(cfg['root']);assert cfg['host']=='90.90.93.81'
run=root/('group4-profile-'+str(time.time_ns()));run.mkdir()
r=dict(status='RUNNING',run=str(run),revision=cfg['revision'],host=cfg['host'],cann=cfg['cann'])
try:
 old=Path('/root/deepep-build-validation/ubx-ep16-combine-group4-a6706f3-host81-v1/group4-resume-1796588666526499142')
 data=json.loads((old/'combine-clock.json').read_text());r['existing_plain_pipes']={};r['pipe_order']=['Vec','Scalar','MTE2','MTE3'];r['pipe_unit']='raw_ratio'
 for bs in (64,128):
  rank=data[f'v2_bs{bs}']['slow_rank'];v=pipes(old/'combine-traces'/f'v2_bs{bs}'/f'rank_{rank:03d}')
  r['existing_plain_pipes'][str(bs)]=[v.get('aiv_'+x+'_ratio') for x in ('vec','scalar','mte2','mte3')]
 p=subprocess.run(['python3',str(root/'scripts/clear_devices_for_test.py')],capture_output=True,text=True,timeout=80)
 (run/'cleanup.json').write_text(p.stdout);assert p.returncode==0
 r['pre']=check_cards_idle();assert r['pre']['idle16'],'Device admission failed'
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+cfg['cann']+'/set_env.sh >/dev/null 2>&1; env -0']).decode('utf-8',errors='surrogateescape')
 env=dict(x.split('=',1) for x in raw.split('\0') if '=' in x)
 env.update(SHMEM_ROOT=cfg['sdk'],DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_PATH='group4',DEEPEP_UBX_EP16_COMBINE_MODE='v2',DEEPEP_UBX_EP16_DIRECT_SEND_CORES='24',DEEPEP_UBX_EP16_COMBINE_META='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',OMP_NUM_THREADS='1')
 env['LD_LIBRARY_PATH']=cfg['sdk']+'/lib:'+env.get('LD_LIBRARY_PATH','')
 for k in ('EP_JIT_CACHE_DIR','DEEP_JIT_CACHE_DIR','XDG_CACHE_HOME'):env[k]=str(root/'jit-cache')
 cmd=[root/'runtime/bin/python',root/'scripts/npu_group4_profile.py','--seed','1','--batches','64','128','--st-path',root/'source/tests/elastic/test_ep_low_latency.py','--work-dir',run/'traces','--out',run/'results.json','--master-port','30411','--shmem-endpoint','tcp://127.0.0.1:30412']
 with (run/'device.log').open('w') as f:
  p=subprocess.Popen([str(a) for a in cmd],env=env,cwd=root,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
  r.update(device_launch=True,owned_pgid=p.pid);(run/'receipt.json').write_text(json.dumps(r,indent=2))
  try:rc=p.wait(timeout=1000)
  except subprocess.TimeoutExpired:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=8)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
   raise RuntimeError('Owned profiling timed out; preserve log without replay')
 r['device_exit_code']=rc
 if rc:
  lines=(run/'device.log').read_text(errors='replace').splitlines()
  hits=[i for i,s in enumerate(lines) if 'terminated with the following error' in s]
  selected=[s[:200] for s in lines if re.search('error:|AssertionError|RuntimeError|ValueError|TypeError',s)][:4]
  if hits:selected += [s[:160] for s in lines[hits[-1]:][-14:]]
  r['first_errors']=[]
  for s in selected:
   if len(json.dumps(r['first_errors']+[s]).encode())>1500:break
   r['first_errors'].append(s)
 assert rc==0,'Profiling worker failed; inspect saved evidence before continuation'
 d=json.loads((run/'results.json').read_text());assert set(d)=={'plain_bs64','diag_bs64','plain_bs128','diag_bs128'}
 fields=['total','metadata','plan','credit','probe','empty_probe','read_raw','vector_issue','pack_issue','slot_wait','drain_call','last_ready_rel','tasks','packets']
 r['role_unit']='us_except_tasks_packets';r['role_fields']=fields;r['role_rows']=['slow_card_core_median','median_card_core_median'];r['kernel_columns']=['plain_mean','diag_mean','plain_tail10','diag_tail10','plain_slow_rank','diag_slow_rank','diag_envelope','diag_kernel10'];r['cases']={}
 for bs in (64,128):
  plain=d[f'plain_bs{bs}'];diag=d[f'diag_bs{bs}'];rank=plain['slow_rank'];stages=diag['rank_stages'][rank]['stages'];case={}
  case['kernel']=[plain['slow_mean'],diag['slow_mean'],plain['tail10_slow_mean'],diag['tail10_slow_mean'],rank,diag['slow_rank'],round(stages['envelope_us'],3),round(stages['kernel10_us'],3)]
  case['finish_max']=stages['role_finish_max_means'];case['roles']={};case['total_core_min_med_max']={}
  for role in ('send','group','final'):
   case['roles'][role]=[[round(stages['roles'][role].get(k,[0,0,0])[1],3) for k in fields],[round(st.median(x['stages']['roles'][role].get(k,[0,0,0])[1] for x in diag['rank_stages']),3) for k in fields]]
   case['total_core_min_med_max'][role]=stages['roles'][role]['total']
  r['cases'][str(bs)]=case
 r['status']='PASS'
except Exception as exc:r.update(status='FAIL',error=str(exc)[-240:])
r['post']=check_cards_idle()
if not r['post']['idle16']:r['status']='FAIL'
(run/'receipt.json').write_text(json.dumps(r,indent=2))
compact=json.loads(json.dumps(r));s=json.dumps(compact,ensure_ascii=True,separators=(',',':'))
if len(s.encode())>=3000 and 'cases' in compact:
 compact['role_rows']=['slow_card_core_median'];compact['full_statistics_saved']=True
 for case in compact['cases'].values():
  for role in case['roles']:case['roles'][role]=case['roles'][role][:1]
 s=json.dumps(compact,ensure_ascii=True,separators=(',',':'))
assert len(s.encode())<3100;print(s)
