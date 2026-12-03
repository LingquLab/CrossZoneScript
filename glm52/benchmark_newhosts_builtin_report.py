"""Use the provided result tools on existing validated logs; never launch a benchmark."""
import concurrent.futures
import hashlib
import json
import logging
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import warnings

warnings.filterwarnings('ignore',category=DeprecationWarning)
logger=logging.getLogger('paramiko');logger.addHandler(logging.NullHandler());logger.propagate=False
STATE=Path(tempfile.gettempdir())/'tilexr-validation-f0e03742/benchmark-newhosts-768m7k-1'
PROJECT=Path('C:/Users/l00654177/AppData/Roaming/WeLink_Desktop/appdata/IM/l00654177/DownloadFiles/benchmark_opt/UB_MicroBenchmark-v2-arbitrary-grain-20260916')
ROOT=Path('C:/Users/l00654177/Desktop/拓扑信息/benchmark_opt_builtin_report_16p_768mib_7kib_1')
WORK='/root/.cache/benchmark-opt-f0e03742/768m7k16p-1/profiling-floor-1'
assert not ROOT.exists(),'Report directory already exists; inspect saved results before repeating'
access=STATE/'benchmark_newhosts_access.py'
assert hashlib.sha256(access.read_text().encode()).hexdigest()=='ed1dd10b684b00e79d7d8fbc63680bfa638305757a6c84d537cca6d9ae8c86bd'
helpers=runpy.run_path(str(access))
expected_tools={'test_case/tilexr/organizeResult.py':'3e77023038b7f65464726bcc050017f9e5fef12ff1b03561b92a24da30520928','test_case/tilexr/suite.py':'2ced5aaacff3f4da64d0dd2d85202e96be83ef6139e3d1c54efa785d634dd111','docs/tilexr_aiv_urma/tools/plot_jetty_timeline.py':'56d49f2b590a9a5bb08c81130c6a02010d7a4212cacd1c3c6869da4fb91ac43e'}
for name,digest in expected_tools.items():assert hashlib.sha256((PROJECT/name).read_bytes()).hexdigest()==digest

def collect(item):
 node,host=item;client=helpers['connect'](host)
 try:
  sftp=client.open_sftp()
  try:
   def read(name,limit=2097152):
    with sftp.open(WORK+'/'+name,'rb') as stream:data=stream.read(limit+1)
    assert len(data)<=limit,'Saved log exceeds bounded collection size'
    return data
   proof=json.loads(read('result.json',100000))
   assert proof['status']=='PASS' and proof['system_rootinfo_unchanged'] and not proof['remaining_task_processes']
   records=proof['ranks'];assert sorted(row['rank'] for row in records)==list(range(node*8,node*8+8))
   assert all(row['native_exit']==0 and row['correctness_validated'] and row['execution_result_valid'] and row['validation_rounds']==1 and row['segment_rows']==13 for row in records)
   files={'op.json':read('op.json')}
   for rank in range(node*8,node*8+8):
    for suffix in ('stdout','stderr'):files['rank-'+str(rank)+'.'+suffix]=read('rank-'+str(rank)+'.'+suffix)
    files['config-rank-'+str(rank)+'.json']=read('config-rank-'+str(rank)+'.json',100000)
   return {'host':host,'proof':proof,'files':files}
  finally:sftp.close()
 finally:client.close()

with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:collected=list(pool.map(collect,enumerate(helpers['TARGETS'])))
assert len({row['files']['op.json'] for row in collected})==1
op=json.loads(collected[0]['files']['op.json'])
assert op['operator']=='write_bw_alltoall' and op['data_para']['wqe_size']==7168 and op['data_para']['repeat_num']==7021 and op['data_para']['rank_send_bytes']==754897920
ROOT.mkdir(parents=True,exist_ok=False)
case_dir=ROOT/'profiling_floor_16p_7kib';case_dir.mkdir()
output=case_dir/'output';output.mkdir()
(case_dir/'op.json').write_text(json.dumps(op),encoding='utf-8')
(output/'op.json').write_text(json.dumps(op),encoding='utf-8')
locations=[{'rank':rank,'host':helpers['TARGETS'][rank//8],'device':rank%8} for rank in range(16)]
case={'name':'profiling_floor_16p_7kib','operator':'write_bw_alltoall','ranks':locations,'warmup_iterations':5,'measured_iterations':1,'run_repetitions':1,'retest':False,'timeout_seconds':300,'environment':{'project_root':str(PROJECT),'control_host':helpers['TARGETS'][0]}}
(case_dir/'case.json').write_text(json.dumps(case),encoding='utf-8')
(output/'case.json').write_bytes((case_dir/'case.json').read_bytes())
return_codes={};provenance={'operation':'offline import of existing validated AllToAll logs','kernel_launch':False,'native_work':WORK,'source_tools_sha256':expected_tools,'ranks':[]}
for node,row in enumerate(collected):
 for record in row['proof']['ranks']:
  rank=record['rank'];return_codes[str(rank)]=record['native_exit']
  original_out=row['files']['rank-'+str(rank)+'.stdout'];original_err=row['files']['rank-'+str(rank)+'.stderr']
  log=original_out+b'\n'+original_err
  (output/('rank'+str(rank)+'.log')).write_bytes(log)
  config=row['files']['config-rank-'+str(rank)+'.json']
  (case_dir/('new_config.json' if rank==0 else 'rank'+str(rank)+'.json')).write_bytes(config)
  provenance['ranks'].append({'rank':rank,'host':row['host'],'native_exit':record['native_exit'],'correctness_validated':True,'validation_rounds':record['validation_rounds'],'stdout_sha256':hashlib.sha256(original_out).hexdigest(),'stderr_sha256':hashlib.sha256(original_err).hexdigest(),'combined_log_sha256':hashlib.sha256(log).hexdigest()})
run={'return_codes':return_codes,'runner_error':None,'imported_existing_execution':True,'kernel_launch':False}
(output/'run.json').write_text(json.dumps(run),encoding='utf-8')
(ROOT/'source-provenance.json').write_text(json.dumps(provenance,ensure_ascii=False,indent=2),encoding='utf-8')
env=dict(os.environ);env['PYTHONDONTWRITEBYTECODE']='1';env['PYTHONIOENCODING']='utf-8'
command=[sys.executable,str(PROJECT/'test_case/tilexr/organizeResult.py'),str(ROOT),'--reparse']
with (ROOT/'organize.stdout').open('wb') as out,(ROOT/'organize.stderr').open('wb') as err:
 process=subprocess.run(command,cwd=PROJECT,env=env,stdout=out,stderr=err,timeout=150)
state={'status':'FAIL','kernel_launch':False,'operation':'provided result tools on existing profiling logs','report_root':str(ROOT),'organize_exit':process.returncode}
(STATE/'builtin-report-1-controller.json').write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8')
assert process.returncode==0,'Provided organizer failed; inspect saved report logs without repeating any NPU work'
result_path=output/'result.json';result=json.loads(result_path.read_text(encoding='utf-8'))
assert result['passed'] and result['jetty_timing_complete'] and len(result['jetty_timings'])==208
assert len(result['round_results'])==1 and result['round_results'][0]['passed']
files=[]
for path in sorted(ROOT.rglob('*')):
 if path.is_file() and path.suffix.lower() in ('.html','.svg','.csv','.json'):
  files.append({'path':path.relative_to(ROOT).as_posix(),'bytes':path.stat().st_size})
assert any(row['path'] == 'visualization.html' for row in files)
assert result['jetty_visualization']['ok'] and Path(result['jetty_visualization']['html_file']).is_file()
assert any(row['path'].endswith('bandwidth_summary.csv') for row in files)
state.update(status='PASS',result_path=str(result_path),passed=True,jetty_samples=len(result['jetty_timings']),rounds=len(result['round_results']),metrics={key:result[key] for key in ('single_rank_GBps','aggregate_GBps','measured_rounds','rank_send_bytes','active_rank_send_bytes') if key in result},generated_files=files)
for name,digest in expected_tools.items():assert hashlib.sha256((PROJECT/name).read_bytes()).hexdigest()==digest
state['provided_tools_unchanged']=True
(STATE/'builtin-report-1-controller.json').write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8')
report=json.dumps(state,ensure_ascii=False);assert len(report.encode())<18000;print(report)
