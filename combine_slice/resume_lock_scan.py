"""Resume missing measurements with locks, BS1024 first, compatible capacity scans."""
import argparse,contextlib,hashlib,io,json,sys,time
from pathlib import Path


def sources(here):
 import config_scan,locked_launch
 worker=config_scan.worker_source(here)
 runtime=locked_launch.runtime(config_scan.runtime_source(here))
 holder=locked_launch.NODE_HOLDER
 runtime=runtime.replace("bs=JOB['bs'],variants=JOB['variants'],", "bs=JOB['sizes'][0],sizes=JOB['sizes'],capacity=JOB['capacity'],variants=JOB['variants'],")
 assert "sizes=JOB['sizes']" in runtime
 for label,text in [('worker',worker),('runtime',runtime),('holder',holder)]:compile(text,label,'exec')
 return worker,runtime,holder


def pending(completed):
 import config_scan
 done=[key+'/cap'+str(1024 if int(key.split('bs')[1])>512 else 512) for key in completed]
 queue=config_scan.batches(done)
 priority={'G0':0,'G1':1}
 queue.sort(key=lambda j:(0 if j['capacity']==1024 and j['group'] in priority else 1,priority.get(j['group'],2)))
 return queue


def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);args=json.loads(Path(p.parse_args().args_file).read_text())
 here=Path(__file__).resolve().parent;sys.path.insert(0,str(here));root=Path.cwd()
 import run,split_run,config_scan
 execution=root/'runs/combine-slice-fresh-run/4/execution'
 assert json.loads((execution/'script-source.json').read_text())['commit']=='6fad1371b9f27b65d69a65331cfac519300c76e6'
 assert json.loads((execution/'execution.json').read_text())['status'] in ['EXITED','CANCELLED','TIMED_OUT']
 audit=root/'combine-slice-fresh-20261217-lock-scan-audit';assert not audit.exists(),'ALREADY_ATTEMPTED';audit.mkdir()
 # Exact-owned recovery: old driver is terminal; never touch unrelated processes or lock files.
 cleanup=(here/'stop_locked.py').read_text().replace('combine-slice-fresh-run/3/','combine-slice-fresh-run/4/').replace('33b2a0f45e1d0c9e58c6866e7ee2c330982b8dee','6fad1371b9f27b65d69a65331cfac519300c76e6').replace('fresh-locked-a[1-9][0-9]?','fresh-idle-only-a[1-9][0-9]?').replace('combine-slice-fresh-20261217-lock-switch-stop.json','combine-slice-fresh-20261217-lock-scan-recovery.json')
 with contextlib.redirect_stdout(io.StringIO()):exec(compile(cleanup,'recover-previous-owned','exec'),dict(__name__='recovery',__file__=str(here/'stop_locked.py')))
 recovered=json.loads((root/'combine-slice-fresh-20261217-lock-scan-recovery.json').read_text())
 assert recovered['cleanup_confirmed'] and recovered['driver_termination_confirmed'] and recovered['jump_controllers_remaining']==0
 report=json.loads((root/'combine-slice-fresh-20261217-full.json').read_text());(audit/'previous-report.json').write_text(json.dumps(report))
 assert len(report['completed_keys'])==len(set(report['completed_keys']))
 assert set(report['completed_keys'])=={r['group']+'/bs'+str(r['bs']) for r in report['results']}
 assert all(r['correctness'] and r['bitwise_reference'] and r['max_diff']==0 and r['urma_rows_correct'] for r in report['results'])
 report['historical_failed_jobs']=report.get('historical_failed_jobs',[])+report.get('failed_jobs',[]);report['failed_jobs']=[];report['all_finished_owned_remaining_zero']=True
 worker,runtime,holder=sources(here)
 cpu=split_run.PREPARE_CPU.replace("target=root/'worker_split.py'","target=root/'worker_scan.py'")
 prepared=run.invoke(args,'PACKAGES='+repr(json.loads((here/'packages.json').read_text()))+'\nWORKER='+repr(worker)+'\nCPU='+repr(cpu)+'\n'+split_run.PREPARE_REMOTE,80)
 assert prepared['ready'] and len(prepared['nodes'])==8 and all(n['worker_sha256']==hashlib.sha256(worker.encode()).hexdigest() for n in prepared['nodes'])
 (audit/'prepared.json').write_text(json.dumps(prepared))
 engine=run.load('locked_scan_engine',here.parent/'hybrid_bench/run.py');policy=run.load('locked_scan_policy',here/'monitor_policy.py')
 supervisor=engine.SUPERVISOR.replace("str(root/'worker.py')","str(root/'worker_scan.py')").replace("str(root/'jit'/CFG['label'])","str(root/'jit'/CFG['kind'])")
 supervisor=supervisor.replace("env.update(CFG.get('experiment_env',{}))","env.update(CFG.get('experiment_env',{}))\nenv.update(TMPDIR=str(root/'tmp'),TMP=str(root/'tmp'),TEMP=str(root/'tmp'))")
 supervisor=supervisor.replace('if owned():cleanup()','for _ in range(3):\n  if not owned():break\n  cleanup()')
 host=policy.record_only_host(engine.HOST);compile(supervisor,'scan-supervisor','exec')
 for name in ['combine-slice-paused.json','combine-slice-fresh-20261217-paused.json']:
  (root/name).write_text(json.dumps(dict(paused=False,resume_authorized=True,resource_locks_required=True,subject='combine-slice-lock-scan/1',updated_at_epoch=time.time())))
 queue=pending(report['completed_keys']);deadline=time.monotonic()+5400;attempt=0
 def save(state):
  report['state']=state;report['pending_jobs']=queue[:];report['execution_mode']='one_config_same_capacity_scan';report['resource_lock']='/tmp/megamoe-eight-npu.lock'
  (root/'combine-slice-fresh-20261217-full.json').write_text(json.dumps(report))
  summary=split_run.compact(report);summary.update(execution_mode=report['execution_mode'],resource_lock=report['resource_lock'])
  encoded=json.dumps(summary,separators=(',',':'));assert len(encoded.encode())<16000
  (audit/'summary.json').write_text(encoded);return encoded
 save('WAITING_IDLE')
 while queue:
  remaining=int(deadline-time.monotonic())
  if remaining<520:print(save('AUTO_BUDGET_ENDED'));return
  job=queue.pop(0);attempt+=1;run_id='combine-slice-e5b6781b-20261217-lock-scan-a'+str(attempt)
  job['bs']=job['sizes'][0]
  active=dict(run_id=run_id,job=job,attempt=attempt);(audit/'active.json').write_text(json.dumps(active))
  code='RUN_ID='+repr(run_id)+'\nATTEMPT='+str(attempt)+'\nPORT_BASE=62000\nWAIT_BUDGET='+str(min(900,remaining-500))+'\nPLAN_SOURCE='+repr((here/'plan.py').read_text())+'\nNPU_SOURCE='+repr(engine.NPU_SOURCE)+'\nSUPERVISOR='+repr(supervisor)+'\nHOST='+repr(host)+'\nCOLLECT='+repr(split_run.COLLECT)+'\nJOB='+repr(job)+'\nLOCK_HOLDER='+repr(holder)+'\n'+runtime
  current=run.invoke(args,code,min(remaining+60,1500),run_id)
  (audit/(run_id+'.json')).write_text(json.dumps(current));report['last_attempt']=current
  report['attempts'].append(dict(job=job['id'],run_id=run_id,state=current['state'],sizes=job['sizes'],npu_window_seconds=current.get('npu_window_seconds'),result_count=len(current['results'])))
  if current['state']=='CLEANUP_UNCONFIRMED':
   report['all_finished_owned_remaining_zero']=False;queue.insert(0,job);print(save('CLEANUP_UNCONFIRMED'));raise SystemExit(1)
  if current['state'] in ['LOCK_NOT_ACQUIRED','FRESH_GATE_NOT_IDLE','WAITING_IDLE_WINDOW_ENDED']:
   queue.insert(0,job);save('WAITING_IDLE')
   if current['state']=='LOCK_NOT_ACQUIRED':time.sleep(5)
   continue
  for row in current['results']:
   key=row['group']+'/bs'+str(row['bs']);assert key not in report['completed_keys']
   report['results'].append(row);report['completed_keys'].append(key)
  if current['state']!='JOB_COMPLETE':report['failed_jobs'].append(dict(job=job['id'],state=current['state']))
  save('CONTINUING')
 report['selection']=split_run.choose_combination(report['results'])
 report['gates']=run.gates(report['results'])
 complete=not pending(report['completed_keys'])
 print(save('BATCH_COMPLETE' if complete else 'PARTIAL_COMPLETE'))
 if not complete:raise SystemExit(1)
if __name__=='__main__':main()
