"""Compare preserved PR1 goal results with the exact saved 241-us R8 reference."""
import argparse,csv,json,math,os,statistics
from collections import defaultdict
from pathlib import Path

METRICS=('mean','median','min','max','p95','standard_deviation','coefficient_of_variation')
BASELINE=241.175394375


def describe(values):
 values=list(values)
 assert values and all(math.isfinite(x) and x>=0 for x in values)
 ordered=sorted(values);position=(len(values)-1)*.95;i=int(position);mean=statistics.mean(values)
 sd=statistics.stdev(values) if len(values)>1 else 0.
 return dict(count=len(values),mean=mean,median=statistics.median(values),min=ordered[0],max=ordered[-1],
     p95=ordered[i]+(ordered[min(i+1,len(values)-1)]-ordered[i])*(position-i),standard_deviation=sd,
     coefficient_of_variation=sd/mean if mean else None)


def validate(data,expected_commit):
 assert data['status']=='PASS' and data['ranks']==64 and data['batch_size']==256
 assert (data['submitted_per_rank'],data['discarded_per_rank'],data['retained_per_rank'])==(30,5,25)
 assert data['timer_in_performance'] and data['trace_json_files']==192 and data['end_to_end_latency'] is None
 assert len(data['identities'])==64 and {x['rank'] for x in data['identities']}==set(range(64))
 for row in data['identities']:
  assert row['deepgemm_revision']==expected_commit and row['timer_protocol']==5
  assert row['submitted_calls']==30 and row['discarded_calls']==5 and row['retained_calls']==25
  assert row['padding_calls']==20 and row['padding_shape']==[20000,30000] and row['padding_dtype']=='bfloat16'
  assert row['sequence']=='AllReduce -> torch.npu.synchronize -> 20 exp -> 30 full'
  assert row['dispatch']=='tilexr-urma' and row['combine']=='tilexr-urma-v0' and row['low_latency']
  assert row['timer_in_performance'] and row['timer_diagnostic_samples']==3
  assert len(row['correctness_cases'])==5 and all(x['status']=='PASS' for x in row['correctness_cases'])
 assert len(data['kernel_details'])==1
 detail=data['kernel_details'][0]
 assert detail['accelerator_core']=='MIX_AIC' and detail['pooled_duration_us']['count']==1600
 assert {x['rank'] for x in detail['per_rank']}==set(range(64)) and len(detail['per_iteration'])==25
 assert all(x['duration_us']['count']==25 for x in detail['per_rank'])
 assert data['receive_block_statistics']['pooled_duration_us']['count']==36864
 assert {x['rank'] for x in data['receive_block_statistics']['per_rank']}==set(range(64))


def write_csv(path,rows):
 with path.open('w',newline='',encoding='utf-8-sig') as stream:
  writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)


def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
 args=json.loads(parser.parse_args().args_file.read_text());assert set(args)=={'attempt'} and 1<=args['attempt']<=999
 attempt=args['attempt'];base=Path.home()/'Desktop/URMA技术报告/megamoe/recv_block_bench_20261217_5acbd76/ep64-balanced'
 display=base/f'comparison-pr1-reduce-a{attempt:03d}'
 if os.name=='nt':base=Path('\\\\?\\'+str(base.absolute()))
 roots=dict(previous_r8=base/'candidate-r8',merged_pr1=base/f'candidate-pr1-reduce-a{attempt:03d}')
 data={name:json.loads((root/'performance-analysis.json').read_text()) for name,root in roots.items()}
 for name,root in roots.items():
  proof=json.loads((root/'preservation.json').read_text());assert proof['all_sha256_verified'] and proof['trace_json_files']==192 and proof['all_task_workers_exited']
 validate(data['previous_r8'],'64968df49582cbf2941121a5660bd6f46627250a')
 validate(data['merged_pr1'],'f14e5a51c58805e8cc6af0d3cf2cc99847a5e5bc')
 assert abs(data['previous_r8']['kernel_details'][0]['pooled_duration_us']['mean']-BASELINE)<1e-9
 native_traces=0
 for row in data['merged_pr1']['identities']:
  assert row['hccl_npu_socket_port_range']=='auto' and row['resource_locks_used'] is False
  assert len(row['native_mte_correctness'])==5 and all(x['status']=='PASS' for x in row['native_mte_correctness'])
  path=roots['merged_pr1']/f"rank{row['rank']:04d}"/'native-mte-timer'
  files=list(path.glob('*_timer.json'));assert len(files)==1
  capture=json.loads(files[0].read_text());assert capture['metadata']['timer_protocol']==11 and capture['traceEvents']
  native_traces+=1
 output=base/f'comparison-pr1-reduce-a{attempt:03d}';output.mkdir(exist_ok=True)
 summary={};kernel_rows=[];block_rows=[];iteration_rows=[];tile_rows=[];by_variant={}
 for name,analysis in data.items():
  detail=analysis['kernel_details'][0];block=analysis['receive_block_statistics']
  by_variant[name]={x['rank']:x for x in detail['per_rank']}
  for row in detail['per_rank']:
   kernel_rows.append(dict(variant=name,rank=row['rank'],count=25,**{key:row['duration_us'][key] for key in METRICS},**{'wait_'+key:row['wait_us'][key] for key in METRICS}))
  for row in block['per_rank']:
   block_rows.append(dict(variant=name,rank=row['rank'],**row['duration_us']))
  for row in detail['per_iteration']:
   iteration_rows.append(dict(variant=name,iteration=row['iteration'],fastest_rank=row['fastest_rank'],slowest_rank=row['slowest_rank'],**row['duration_us']))
  tiles=defaultdict(list)
  for rank in block['per_rank']:
   assert len(rank['per_core'])==32
   for core in rank['per_core']:
    for sample in core['samples']:tiles[sample['tile']].append(sample['duration_us'])
  assert set(tiles)==set(range(6))
  for tile,values in sorted(tiles.items()):tile_rows.append(dict(variant=name,tile=tile,**describe(values)))
  summary[name]=dict(kernel=detail['pooled_duration_us'],kernel_wait=detail['pooled_wait_us'],block=block['pooled_duration_us'],
      fastest_mean_rank=detail['fastest_mean_rank'],slowest_mean_rank=detail['slowest_mean_rank'],
      slowest_rank_per_iteration=detail['slowest_rank_per_iteration_us'],aiv_metadata=describe(x['duration_us'] for x in analysis['aiv_metadata_records']))
 old=summary['previous_r8']['kernel']['mean'];new=summary['merged_pr1']['kernel']['mean']
 ranks=[]
 for rank in range(64):
  before=by_variant['previous_r8'][rank]['duration_us'];after=by_variant['merged_pr1'][rank]['duration_us']
  ranks.append(dict(rank=rank,previous_mean_us=before['mean'],merged_mean_us=after['mean'],change_percent=100*(after['mean']/before['mean']-1),previous_p95_us=before['p95'],merged_p95_us=after['p95']))
 tables={'kernel-per-rank.csv':kernel_rows,'block-per-rank.csv':block_rows,'kernel-per-iteration.csv':iteration_rows,'block-per-tile.csv':tile_rows,'per-rank-comparison.csv':ranks}
 for name,rows in tables.items():write_csv(output/name,rows)
 result=dict(status='MEASURED',performance_acceptance='PASS' if new<=BASELINE else 'REGRESSION',non_degradation=new<=BASELINE,
     baseline_kernel_mean_us=BASELINE,merged_kernel_mean_us=new,kernel_mean_change_percent=100*(new/old-1),attempt=attempt,
     destination=str(display),summary=summary,per_tile=tile_rows,ranks_not_slower=sum(x['change_percent']<=0 for x in ranks),
     rank_change_percent_min=min(x['change_percent'] for x in ranks),rank_change_percent_max=max(x['change_percent'] for x in ranks),
     csv_files=list(tables),preserved_dispatch_v5_trace_json_files=384,new_native_v11_trace_json_files=native_traces,
     end_to_end_latency_measured=False,comparison_design='Separate runs with identical capture protocol; not interleaved paired A/B',
     validation_scope=data['merged_pr1']['validation_scope'],npu_workload_replayed=False)
 (output/'comparison.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 lines=['# PR #1 合入版性能验收','',f"验收：{result['performance_acceptance']}。先前原始均值 {old:.6f} µs，本轮 {new:.6f} µs，变化 {result['kernel_mean_change_percent']:+.3f}%。",'',
   '| 指标 | 合入前 | 合入后 |','|---|---:|---:|']
 for kind in ('kernel','block'):
  for metric in ('mean','median','p95','standard_deviation','coefficient_of_variation'):
   lines.append(f"| {kind} {metric} | {summary['previous_r8'][kind][metric]:.6f} | {summary['merged_pr1'][kind][metric]:.6f} |")
 lines += ['', '每卡原始 30 次目标调用，弃前 5 次，统计后 25 次；共 1600 条 profiler kernel/task 样本。',
   '完整 recv block 的 native v5 包络独立统计：64 ranks × 3 captures × 32 cores × 6 tiles，共 36864 样本。',
   'kernel/task、等待时间、完整 recv block 与 AIV_METADATA 分开呈现，不相加作为算子耗时。',
   '合入前后各 192 份 URMA trace JSON；本轮另有 64 份原生 MTE v11 trace。所有原始文件 SHA256 已验证。',
   '本轮启用任务级动态 HCCL NPU 端口，不获取资源锁。',result['validation_scope'],result['comparison_design']]
 (output/'RESULTS.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
 print(json.dumps(result,ensure_ascii=True))
if __name__=='__main__':main()
