"""Preserve a completed run and compare all measured versions without NPU replay."""
import argparse,json,os,subprocess,sys
from pathlib import Path

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
 assert json.loads(parser.parse_args().args_file.read_text())=={}
 state=Path.cwd()/'rbp-reduce-goal-control'
 run=json.loads((state/'candidate-result.json').read_text())
 assert run['status']=='PASS' and run['all_64_idle_at_launch'] and not run['resource_locks_used']
 attempt=run['attempt'];here=Path(__file__).parent
 for name,arguments,timeout in [('archive',{'variant':'candidate'},1800),('compare',{'attempt':attempt},180)]:
  args=state/f'post-{name}-args.json';args.write_text(json.dumps(arguments))
  result=subprocess.run([sys.executable,str(here/(name+'.py')),'--args-file',str(args)],capture_output=True,timeout=timeout)
  (state/f'post-{name}.stdout').write_bytes(result.stdout);(state/f'post-{name}.stderr').write_bytes(result.stderr)
  (state/f'post-{name}-execution.json').write_text(json.dumps(dict(exit=result.returncode)))
  if result.returncode:
   lines=result.stderr.decode(errors='replace').splitlines()
   raise RuntimeError(json.dumps(dict(phase=name,exit=result.returncode,detail=lines[-1][-2500:] if lines else 'See saved phase receipt',npu_workload_replayed=False)))
 base=Path.home()/'Desktop/URMA技术报告/megamoe/recv_block_bench_20261217_5acbd76/ep64-balanced'
 if os.name=='nt':base=Path('\\\\?\\'+str(base.absolute()))
 roots={'previous_r8':base/'candidate-r8','merged_first':base/'candidate-pr1-goal-a001','merged_chunk':base/'candidate-pr1-chunk-a002','merged_reduce':base/f'candidate-pr1-reduce-a{attempt:03d}'}
 experiments={}
 for name,root in roots.items():
  proof=json.loads((root/'preservation.json').read_text())
  assert proof['all_sha256_verified'] and proof['trace_json_files']==192 and proof['all_task_workers_exited']
  analysis=json.loads((root/'performance-analysis.json').read_text())
  assert len(analysis['kernel_details'])==1 and analysis['kernel_details'][0]['pooled_duration_us']['count']==1600
  experiments[name]=dict(commit=analysis['identities'][0]['deepgemm_revision'],kernel=analysis['kernel_details'][0]['pooled_duration_us'],trace_json_files=192)
 comparison=json.loads((base/f'comparison-pr1-reduce-a{attempt:03d}'/'comparison.json').read_text())
 report={key:value for key,value in comparison.items() if key!='per_tile'}
 report['all_measured_experiments']=experiments
 report['new_archive']=json.loads((roots['merged_reduce']/'preservation.json').read_text())
 (state/'postprocess-result.json').write_text(json.dumps(report,indent=2))
 (base/f'comparison-pr1-reduce-a{attempt:03d}'/'all-experiments-summary.json').write_text(json.dumps(experiments,indent=2))
 print(json.dumps(report,ensure_ascii=True))

if __name__=='__main__':main()
