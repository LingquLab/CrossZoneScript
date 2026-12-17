"""Audit the completed goal and preserve its execution evidence in Green only."""
import argparse,csv,hashlib,json,os,shlex,statistics
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from control import Control,ROOT,HOSTS,RUNC,save

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 args=json.loads(p.parse_args().args_file.read_text());assert set(args)=={'attempt'} and 1<=args['attempt']<=999
 attempt=args['attempt'];suffix=f'a{attempt:03d}'
 control=Control();state=control.directory
 base=Path.home()/'Desktop/URMA技术报告/megamoe/recv_block_bench_20261217_5acbd76/ep64-balanced'
 display=base/('comparison-pr1-reduce-'+suffix)
 if os.name=='nt':base=Path('\\\\?\\'+str(base.absolute()))
 root=base/('candidate-pr1-reduce-'+suffix);output=base/('comparison-pr1-reduce-'+suffix)
 report=json.loads((output/'comparison.json').read_text());analysis=json.loads((root/'performance-analysis.json').read_text())
 proof=json.loads((root/'preservation.json').read_text());launch=json.loads((state/f'attempt-{attempt:03d}-started.json').read_text())
 result=json.loads((state/f'attempt-{attempt:03d}-result.json').read_text());recovery=json.loads((Path.cwd()/'rbp-chunk-goal-control/attempt-001-kill-recovery.json').read_text())
 preparation=json.loads((state/'cache-preparation-result.json').read_text())
 assert report['non_degradation'] and report['performance_acceptance']=='PASS'
 assert report['baseline_kernel_mean_us']==241.175394375 and report['merged_kernel_mean_us']<=241.175394375
 durations=[x for row in analysis['kernel_details'][0]['per_rank'] for x in row['duration_samples_us']]
 assert len(durations)==1600 and abs(statistics.mean(durations)-report['merged_kernel_mean_us'])<1e-9
 assert proof['all_sha256_verified'] and proof['all_task_workers_exited'] and proof['trace_json_files']==192
 assert len(list(root.glob('rank*/timer-trace-*/*_timer.json')))==192 and len(list(root.glob('rank*/native-mte-timer/*_timer.json')))==64
 assert result['status']=='PASS' and all(row['ssh_exit']==0 and row['result']['exit']==0 for row in result['hosts'])
 assert launch['all_64_idle_at_launch'] and launch['resource_locks_used'] is False
 assert launch['utc']>=recovery['confirmed_exit_utc']+900 and launch['utc']<control.goal['deadline_epoch']
 assert all(row['result']['finished_utc']<control.goal['deadline_epoch'] for row in result['hosts'])
 assert preparation['status']=='PASS' and not preparation['npu_workload_started']
 assert all(row['result']['both_runtime_jit_entries_ready'] for row in preparation['hosts'])
 assert (state/'cache-preparation-result.json').stat().st_mtime<=(state/f'attempt-{attempt:03d}-started.json').stat().st_mtime
 assert len(analysis['identities'])==64
 for identity in analysis['identities']:
  assert identity['deepgemm_revision']=='f14e5a51c58805e8cc6af0d3cf2cc99847a5e5bc'
  assert identity['chunk_payload_dma'] and identity['chunk_payload_rows']==4 and identity['static_full_route_reduce']
  assert identity['submitted_calls']==30 and identity['discarded_calls']==5 and identity['retained_calls']==25
  assert identity['padding_shape']==[20000,30000] and identity['padding_calls']==20 and identity['padding_dtype']=='bfloat16'
  assert identity['timer_in_performance'] and identity['hccl_npu_socket_port_range']=='auto'
  assert len(identity['correctness_cases'])==len(identity['native_mte_correctness'])==5
  assert all(x['status']=='PASS' for x in identity['correctness_cases']+identity['native_mte_correctness'])
 for name,expected in [('kernel-per-rank.csv',128),('kernel-per-iteration.csv',50),('per-rank-comparison.csv',64)]:
  with (output/name).open(encoding='utf-8-sig',newline='') as f:assert len(list(csv.DictReader(f)))==expected
 executions={}
 for task in ('gpr-run1','gpc-run1','gpc-run2','gpc-run3','gpc-run4','gpc-run5','gpc-run6','gpc-arch1','gpd-prep1','gpd-run1','gpd-run2','gpd-arch1'):
  value=json.loads((Path.cwd()/'runs'/task/'1/execution/execution.json').read_text())
  assert value['status'] in ('EXITED','CANCELLED') and value['exit_code'] is not None,('Controller remains active',task)
  executions[task]=value
 assert executions['gpd-run2']['exit_code']==0 and executions['gpd-arch1']['exit_code']==0
 snapshot=json.loads((Path.cwd()/'rbp-chunk-goal-control/attempt-001-failure-snapshot.json').read_text());assert len(snapshot['hosts'])==8
 verify=r'''
import hashlib,json,sys
from pathlib import Path
r=Path(ROOT_PATH)/'run-candidate-chunk-001';rows=json.loads(sys.stdin.buffer.read())
for row in rows:
 path=Path(row['path']);assert not path.is_absolute() and '..' not in path.parts
 p=r/path;assert p.is_file() and not p.is_symlink() and p.stat().st_size==row['bytes'] and hashlib.sha256(p.read_bytes()).hexdigest()==row['sha256']
print(json.dumps(dict(status='PRESERVED_FAILED_RUN',files_verified=len(rows),all_sha256_verified=True)))
'''.replace('ROOT_PATH',repr('/tmp/pr3-recvbench-20261217-pr1-chunk-r1'))
 def check(row):return control.call(row['alias'],RUNC+shlex.quote(verify),payload=json.dumps(row['result']['files']).encode(),label='final-failure-preservation',timeout=90)
 with ThreadPoolExecutor(max_workers=2) as pool:failure=list(pool.map(check,snapshot['hosts']))
 assert all(row['ssh_exit']==0 and row.get('result') and row['result']['all_sha256_verified'] for row in failure)
 evidence=output/'execution-evidence';evidence.mkdir(exist_ok=True);manifest=[]
 def copy(source,relative):
  destination=evidence/relative;destination.parent.mkdir(parents=True,exist_ok=True);raw=source.read_bytes()
  if destination.exists():assert destination.read_bytes()==raw
  else:destination.write_bytes(raw)
  manifest.append(dict(path=str(relative),bytes=len(raw),sha256=sha(destination)))
 for task in sorted((Path.cwd()/'runs').iterdir()):
  if not task.is_dir() or not task.name.startswith(('gpc-','gpr-','gpd-')):continue
  execution=task/'1/execution/execution.json'
  if not execution.is_file():continue
  if json.loads(execution.read_text())['status'] not in ('EXITED','CANCELLED','EXECUTION_ERROR'):continue
  for name in ('execution.json','stdout.log','stderr.log'):
   source=task/'1/execution'/name
   if source.is_file():copy(source,Path('tasks')/task.name/name)
 for name in ('goal.json',f'attempt-{attempt:03d}-started.json',f'attempt-{attempt:03d}-result.json','cache-preparation-result.json','controller-prelaunch-recovery.json'):
  copy(state/name,Path('controller')/name)
 for name in ('attempt-001-result.json','attempt-001-failure-snapshot.json','attempt-001-kill-recovery.json','attempt-002-result.json'):
  copy(Path.cwd()/'rbp-chunk-goal-control'/name,Path('chunk-controller')/name)
 save(evidence/'manifest.json',manifest)
 audit=dict(status='PASS',attempt=attempt,code_commit='f14e5a51c58805e8cc6af0d3cf2cc99847a5e5bc',performance_acceptance='PASS',
     baseline_kernel_mean_us=241.175394375,measured_kernel_mean_us=report['merged_kernel_mean_us'],
     correctness_ranks=64,urma_cases_per_rank=5,native_cases_per_rank=5,urma_v5_trace_json_files=192,native_v11_trace_json_files=64,
     raw_files_sha256_verified=True,continuous_window='AllReduce -> one synchronize -> 20 BF16 exp [20000,30000] -> 30 MegaMoE; discard5 retain25',
     kernel_samples=1600,csv_files=report['csv_files'],no_resource_locks=True,all_64_idle_at_launch=True,kill_cooldown_at_least_900_seconds=True,
     actual_jit_compiled_and_distributed_before_launch=True,all_test_controllers_terminal=True,all_task_workers_exited=True,
     failed_run_files_still_verified=sum(row['result']['files_verified'] for row in failure),local_execution_evidence_files=len(manifest),
     deadline_utc=control.goal['deadline_utc'],deadline_respected=True,prior_regression_retained=True,
     end_to_end_latency_measured=False,validation_scope=report['validation_scope'],destination=str(display),npu_workload_replayed=False)
 save(output/'goal-audit.json',audit);print(json.dumps(audit))

if __name__=='__main__':main()
