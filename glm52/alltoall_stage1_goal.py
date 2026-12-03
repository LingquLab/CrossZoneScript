"""Run the user's bandwidth stop rule with ten-minute busy polling; preserve every trial."""
import argparse,concurrent.futures,contextlib,hashlib,json,logging,math,os,runpy,subprocess,sys,tempfile,time,uuid,warnings
from pathlib import Path

STATE=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
DESKTOP=Path('C:/Users/l00654177/Desktop/拓扑信息')
PROJECT=Path('C:/Users/l00654177/AppData/Roaming/WeLink_Desktop/appdata/IM/l00654177/DownloadFiles/benchmark_opt/UB_MicroBenchmark-v2-arbitrary-grain-20260916')
WORK='/root/.cache/benchmark-opt-f0e03742/768m7k16p-1'
THRESHOLD=350.0


def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')

def apply_stop_rule(goal,bandwidth):
 assert math.isfinite(bandwidth) and bandwidth>0
 goal['consecutive_below']=goal['consecutive_below']+1 if bandwidth<THRESHOLD else 0
 if bandwidth>=THRESHOLD:goal['stop_reason']='BANDWIDTH_AT_LEAST_350_GBPS'
 elif goal['consecutive_below']>=2:goal['stop_reason']='TWO_CONSECUTIVE_VALID_TESTS_BELOW_350_GBPS'



def report_trial(campaign,trial,helpers):
 report=campaign/('trial-'+str(trial['index'])+'-visualization');report.mkdir(exist_ok=False)
 case_dir=report/'alltoall_4x8_d2_r20';case_dir.mkdir();output=case_dir/'output';output.mkdir()
 run_id=trial['parameters']['run_id']
 def collect(item):
  node,host=item;client=helpers['connect'](host)
  try:
   sftp=client.open_sftp()
   try:
    def read(name,limit=2097152):
     with sftp.open(WORK+'/'+run_id+'/'+name,'rb') as stream:data=stream.read(limit+1)
     assert len(data)<=limit;return data
    proof=json.loads(read('result.json',100000));assert proof['status']=='PASS' and not proof['remaining_task_processes']
    files={'op.json':read('op.json')}
    for rank in range(node*8,node*8+8):
     record=next(r for r in proof['ranks'] if r['rank']==rank);assert record['native_exit']==0 and record['correctness_validated'] and record['validation_rounds']==20
     for suffix in ('stdout','stderr'):files['rank-'+str(rank)+'.'+suffix]=read('rank-'+str(rank)+'.'+suffix)
     files['config-rank-'+str(rank)+'.json']=read('config-rank-'+str(rank)+'.json',10000)
    return {'host':host,'proof':proof,'files':files}
   finally:sftp.close()
  finally:client.close()
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(collect,enumerate(helpers['TARGETS'])))
 assert rows[0]['files']['op.json']==rows[1]['files']['op.json']
 op=json.loads(rows[0]['files']['op.json']);assert op['micro_arch_para']['rounds_per_launch']==20 and op['micro_arch_para']['jetty_num']==19
 for target in (case_dir/'op.json',output/'op.json'):target.write_bytes(rows[0]['files']['op.json'])
 case={'name':'alltoall_4x8_d2_r20','operator':'write_bw_alltoall','ranks':[{'rank':rank,'host':helpers['TARGETS'][rank//8],'device':rank%8} for rank in range(16)],'warmup_iterations':0,'measured_iterations':1,'run_repetitions':1,'retest':False,'timeout_seconds':600,'environment':{'project_root':str(PROJECT),'control_host':helpers['TARGETS'][0]}}
 for target in (case_dir/'case.json',output/'case.json'):save(target,case)
 codes={};provenance={'kernel_launch':False,'source_run_id':run_id,'rank_logs':[]}
 for node,row in enumerate(rows):
  for rank in range(node*8,node*8+8):
   raw=row['files']['rank-'+str(rank)+'.stdout']+b'\n'+row['files']['rank-'+str(rank)+'.stderr']
   (output/('rank'+str(rank)+'.log')).write_bytes(raw)
   (case_dir/('new_config.json' if rank==0 else 'rank'+str(rank)+'.json')).write_bytes(row['files']['config-rank-'+str(rank)+'.json'])
   codes[str(rank)]=0;provenance['rank_logs'].append({'rank':rank,'sha256':hashlib.sha256(raw).hexdigest()})
 save(output/'run.json',{'return_codes':codes,'runner_error':None,'imported_existing_execution':True,'kernel_launch':False});save(report/'source-provenance.json',provenance)
 env=dict(os.environ);env.update(PYTHONDONTWRITEBYTECODE='1',PYTHONIOENCODING='utf-8')
 with (report/'organize.stdout').open('wb') as out,(report/'organize.stderr').open('wb') as err:
  p=subprocess.run([sys.executable,str(PROJECT/'test_case/tilexr/organizeResult.py'),str(report),'--reparse'],cwd=PROJECT,env=env,stdout=out,stderr=err,timeout=150)
 result_path=output/'result.json';assert p.returncode==0 and result_path.is_file(),'Native result tool failed; keep all logs for offline repair'
 result=json.loads(result_path.read_text(encoding='utf-8'));assert result['passed'] and result['jetty_timing_complete'] and len(result['jetty_timings'])==6080
 assert len(result['round_results'])==20 and all(r['passed'] for r in result['round_results']) and result['jetty_visualization']['ok']
 html=report/'visualization.html';assert html.is_file()
 portable=DESKTOP/('visualization-4x8-d2-r20-'+campaign.name+'-trial'+str(trial['index'])+'.html')
 with portable.open('xb') as stream:stream.write(html.read_bytes())
 return {'status':'PASS','report_root':str(report),'entry':str(portable),'bandwidth_csv':str(report/'bandwidth_summary.csv'),'result_json':str(result_path),'jetty_samples':6080,'validated_rounds':20,'built_in_single_rank_GBps':result.get('single_rank_GBps'),'visualization_sha256':hashlib.sha256(html.read_bytes()).hexdigest()}


def main():
 parser=argparse.ArgumentParser();parser.add_argument('--campaign');parser.add_argument('--maximum-session-seconds',type=int,default=3600);args=parser.parse_args()
 assert args.maximum_session_seconds>=600
 import msvcrt
 campaign_lock=(STATE/'alltoall-stage1-goal.lock').open('a+b');campaign_lock.seek(0);campaign_lock.write(b'0');campaign_lock.flush();campaign_lock.seek(0)
 try:msvcrt.locking(campaign_lock.fileno(),msvcrt.LK_NBLCK,1)
 except OSError:raise RuntimeError('A stage-1 goal worker is already active') from None
 folder=Path(args.campaign) if args.campaign else DESKTOP/'alltoall_goal'/('campaign-'+time.strftime('%Y%m%dT%H%M%S',time.gmtime())+'-'+uuid.uuid4().hex[:6])
 folder.mkdir(parents=True,exist_ok=bool(args.campaign))
 path=folder/'goal.json'
 goal=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {'status':'RUNNING','stage':'MULTI_JETTY_ALLTOALL','threshold_per_rank_GBps':THRESHOLD,'stop_after_consecutive_below':2,'test_timeout_seconds':600,'busy_poll_seconds':600,'consecutive_below':0,'trials':[],'busy_checks':[],'campaign':str(folder)}
 save(STATE/'alltoall-goal-active.json',{'campaign':str(folder),'pid':os.getpid(),'started_unix':time.time()})
 start=time.monotonic()
 with (folder/'controller.stderr').open('a',encoding='utf-8') as diagnostic,contextlib.redirect_stderr(diagnostic):
  warnings.filterwarnings('ignore',category=DeprecationWarning);logging.getLogger('paramiko').addHandler(logging.NullHandler());logging.getLogger('paramiko').propagate=False
  access=STATE/'benchmark_newhosts_access.py';assert hashlib.sha256(access.read_text().encode()).hexdigest()=='ed1dd10b684b00e79d7d8fbc63680bfa638305757a6c84d537cca6d9ae8c86bd';helpers=runpy.run_path(str(access))
  try:
   while goal.get('stop_reason') is None:
    next_poll=goal.get('next_check_unix',0)
    if next_poll>time.time():
     goal['status']='WAITING_FOR_IDLE';save(path,goal)
     while time.time()<next_poll:
      if time.monotonic()-start>=args.maximum_session_seconds:
       print(json.dumps({'status':'WAITING_FOR_IDLE','campaign':str(folder),'next_check_unix':next_poll,'kernel_launch':False}));return
      time.sleep(min(30,max(0,next_poll-time.time())))
    attempt=folder/('attempt-'+str(len(goal['busy_checks'])+len(goal['trials'])+1));attempt.mkdir(exist_ok=False)
    command=[sys.executable,str(DESKTOP/'alltoall_quick.py'),'--die0','4','--die1','8','--destinations','2','--rounds','20','--launches','1','--warmup','0','--timeout','600','--diagnostics','1']
    goal.update(status='RUNNING',phase='TEST',next_check_unix=0,current_attempt=str(attempt));save(path,goal)
    with (attempt/'stdout').open('wb') as out,(attempt/'stderr').open('wb') as err:
     process=subprocess.Popen(command,stdout=out,stderr=err,stdin=subprocess.DEVNULL)
     try:code=process.wait(timeout=600)
     except subprocess.TimeoutExpired:
      process.kill();process.wait(timeout=15);goal.update(status='TEST_TIMEOUT_REQUIRES_AUDIT',timeout_seconds=600);save(path,goal);raise RuntimeError('Trial reached 600 seconds; audit task-owned remote children before continuing')
    lines=(attempt/'stdout').read_text(encoding='utf-8',errors='replace').splitlines();summary=json.loads(next(line for line in reversed(lines) if line.startswith('{')))
    result=json.loads((Path(summary['result_directory'])/'result.json').read_text(encoding='utf-8'))
    if result['status']!='PASS':
     busy=[r for r in result.get('readiness',[]) if r['response'].get('status')=='BUSY']
     if busy:
      assert all(r['exit']==0 and not r['result']['remaining_task_processes'] for r in result.get('audit',[]))
      goal['busy_checks'].append({'observed_unix':time.time(),'result_directory':result['result_directory'],'busy':busy});goal['next_check_unix']=time.time()+600;goal['status']='WAITING_FOR_IDLE';save(path,goal);continue
     goal.update(status='TEST_FAILED',failed_result_directory=result['result_directory']);save(path,goal);raise RuntimeError('Invalid test; it is not counted as a below-threshold result')
    assert code==0 and result['validated_ranks']==16 and result['validation_rounds_per_rank']==20
    bandwidth=result['effective_per_rank_GBps'];assert bandwidth>0
    trial={'index':len(goal['trials'])+1,'status':'PASS','parameters':result['parameters'],'bandwidth_per_rank_GBps':bandwidth,'internal_ms_per_round':result['kernel_internal_ms_per_round'],'internal_ms_per_launch':result['kernel_internal_ms_per_launch'],'result_directory':result['result_directory'],'stage_seconds':result['stage_seconds'],'total_elapsed_seconds':result['total_elapsed_seconds']}
    goal['trials'].append(trial);goal['phase']='SAVE_VISUALIZATION';save(path,goal)
    trial['visualization']=report_trial(folder,trial,helpers);save(path,goal)
    apply_stop_rule(goal,bandwidth)
    save(path,goal)
   goal.update(status='STAGE1_COMPLETE',phase='READY_FOR_HCCL_AICPU_ALLTOALL');save(path,goal)
  except Exception as error:
   goal['error_class']=type(error).__name__;goal['error_message']=str(error)[:350];save(path,goal)
   print(json.dumps({'status':goal['status'],'campaign':str(folder),'phase':goal.get('phase'),'error_class':goal['error_class'],'error_message':goal['error_message'],'trials':goal['trials']},ensure_ascii=False));raise SystemExit(1)
 summary={'status':goal['status'],'campaign':str(folder),'stop_reason':goal['stop_reason'],'consecutive_below':goal['consecutive_below'],'busy_checks':len(goal['busy_checks']),'trials':goal['trials'],'next_stage':'HCCL_AICPU_ALLTOALL'}
 text=json.dumps(summary,ensure_ascii=False);assert len(text.encode())<18000;print(text)

if __name__=='__main__':main()
