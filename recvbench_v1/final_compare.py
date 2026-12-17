"""Compare verified saved traces and profiler statistics without another NPU run."""
import argparse,csv,json,math,os,statistics
from collections import defaultdict
from pathlib import Path

def describe(values):
 values=list(values);assert values and all(math.isfinite(x) and x>=0 for x in values)
 ordered=sorted(values);position=(len(values)-1)*.95;i=int(position);mean=statistics.mean(values)
 sd=statistics.stdev(values) if len(values)>1 else 0
 return dict(count=len(values),mean=mean,median=statistics.median(values),min=min(values),max=max(values),p95=ordered[i]+(ordered[min(i+1,len(values)-1)]-ordered[i])*(position-i),standard_deviation=sd,coefficient_of_variation=sd/mean if mean else None)

def write_csv(path,rows):
 with path.open('w',newline='',encoding='utf-8-sig') as f:
  writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
 assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))=={}
 base=Path.home()/'Desktop/URMA技术报告/megamoe/recv_block_bench_20261217_5acbd76/ep64-balanced'
 display=base/'comparison'
 if os.name=='nt':base=Path('\\\\?\\'+str(base.absolute()))
 output=base/'comparison';output.mkdir(exist_ok=True)
 roots={'baseline':base/'baseline','candidate':base/'candidate-r8'}
 analyses={variant:json.loads((root/'performance-analysis.json').read_text(encoding='utf-8')) for variant,root in roots.items()}
 for variant,root in roots.items():
  preservation=json.loads((root/'preservation.json').read_text(encoding='utf-8'))
  assert preservation['all_sha256_verified'] and preservation['trace_json_files']==192 and preservation['all_task_workers_exited']
 for variant,data in analyses.items():
  assert data['status']=='PASS' and data['ranks']==64 and data['batch_size']==256 and data['retained_per_rank']==25 and data['timer_in_performance']
  assert len(data['kernel_details'])==1 and data['kernel_details'][0]['pooled_duration_us']['count']==1600
  assert data['receive_block_statistics']['pooled_duration_us']['count']==36864
  assert data['validation_scope'].startswith('balanced 256/128 only;')
 assert analyses['candidate']['identities'][0]['deepgemm_revision']=='64968df49582cbf2941121a5660bd6f46627250a'
 metrics=('mean','median','min','max','p95','standard_deviation','coefficient_of_variation')
 kernel_rows=[];block_rows=[];iteration_rows=[];tile_rows=[];by_variant={};summary={}
 for variant,data in analyses.items():
  detail=data['kernel_details'][0];block=data['receive_block_statistics']
  assert detail['accelerator_core']=='MIX_AIC'
  by_variant[variant]={'kernel':{r['rank']:r for r in detail['per_rank']},'block':{r['rank']:r for r in block['per_rank']}}
  for rank,row in sorted(by_variant[variant]['kernel'].items()):
   kernel_rows.append(dict(variant=variant,rank=rank,count=row['duration_us']['count'],**{k:row['duration_us'][k] for k in metrics},**{'wait_'+k:row['wait_us'][k] for k in metrics}))
  for rank,row in sorted(by_variant[variant]['block'].items()):
   block_rows.append(dict(variant=variant,rank=rank,count=row['duration_us']['count'],**{k:row['duration_us'][k] for k in metrics}))
  for row in detail['per_iteration']:
   iteration_rows.append(dict(variant=variant,iteration=row['iteration'],**{k:row['duration_us'][k] for k in metrics},fastest_rank=row['fastest_rank'],slowest_rank=row['slowest_rank']))
  tiles=defaultdict(list);source_groups=defaultdict(list)
  for rank in block['per_rank']:
   for core in rank['per_core']:
    for row in core['samples']:
     tiles[row['tile']].append(row['duration_us'])
     # Macro0 assigns strided rows to four cores per self source;
     # contiguous receive assigns the self/adjacent pair to one core.
     owns_self=(core['core']==rank['rank']//2) if variant=='candidate' else (core['core']//4==rank['rank']%8)
     source_groups['cores_containing_self_rows' if owns_self else 'other_cores'].append(row['duration_us'])
  assert set(tiles)==set(range(6))
  assert len(source_groups['cores_containing_self_rows'])==(1152 if variant=='candidate' else 4608)
  for tile,values in sorted(tiles.items()):tile_rows.append(dict(variant=variant,tile=tile,**describe(values)))
  summary[variant]=dict(kernel=detail['pooled_duration_us'],kernel_wait=detail['pooled_wait_us'],block=block['pooled_duration_us'],fastest_mean_rank=detail['fastest_mean_rank'],slowest_mean_rank=detail['slowest_mean_rank'],slowest_rank_per_iteration=detail['slowest_rank_per_iteration_us'],rank_mean_distribution=describe(row['duration_us']['mean'] for row in detail['per_rank']),block_source_groups={name:describe(values) for name,values in source_groups.items()},aiv_metadata=describe(row['duration_us'] for row in data['aiv_metadata_records']))
 gains=[]
 for rank in range(64):
  b=by_variant['baseline'];c=by_variant['candidate']
  bk=b['kernel'][rank]['duration_us'];ck=c['kernel'][rank]['duration_us'];bb=b['block'][rank]['duration_us'];cb=c['block'][rank]['duration_us']
  gains.append(dict(rank=rank,baseline_kernel_mean_us=bk['mean'],candidate_kernel_mean_us=ck['mean'],kernel_reduction_percent=100*(1-ck['mean']/bk['mean']),baseline_block_mean_us=bb['mean'],candidate_block_mean_us=cb['mean'],block_reduction_percent=100*(1-cb['mean']/bb['mean']),baseline_block_p95_us=bb['p95'],candidate_block_p95_us=cb['p95']))
 outputs={'kernel-per-rank.csv':kernel_rows,'block-per-rank.csv':block_rows,'kernel-per-iteration.csv':iteration_rows,'block-per-tile.csv':tile_rows,'per-rank-comparison.csv':gains}
 for name,rows in outputs.items():write_csv(output/name,rows)
 def reductions(kind):
  b=summary['baseline'][kind];c=summary['candidate'][kind]
  return {k:100*(1-c[k]/b[k]) for k in ('mean','median','p95')}
 result=dict(status='PASS',scope='Existing verified baseline and R8 saved artifacts only; no SSH, NPU or capture replay',destination=str(display),summary=summary,percentage_reduction={kind:reductions(kind) for kind in ('kernel','block')},rank_comparison=dict(kernel_means_faster=sum(x['kernel_reduction_percent']>0 for x in gains),block_means_faster=sum(x['block_reduction_percent']>0 for x in gains),kernel_reduction_percent_min=min(x['kernel_reduction_percent'] for x in gains),kernel_reduction_percent_max=max(x['kernel_reduction_percent'] for x in gains)),per_tile=tile_rows,csv_files=list(outputs),trace_json_files=384,end_to_end_latency_measured=False,validation_scope=analyses['candidate']['validation_scope'],comparison_design='Separate runs using identical preparation/capture protocol; no interleaved paired A/B')
 (output/'comparison.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
 text=['# EP64 balanced256 result','', '| Measurement | Baseline mean us | Candidate mean us | Mean reduction |','|---|---:|---:|---:|']
 for kind in ('kernel','block'):text.append('| '+kind+' | %.6f | %.6f | %.3f%% |'%(summary['baseline'][kind]['mean'],summary['candidate'][kind]['mean'],result['percentage_reduction'][kind]['mean']))
 text+=['','384 preserved trace JSON files; all original file SHA256 checks passed.','Timer=1; raw profiler 30 submissions per rank, discard first5 and retain25.','Native block samples: 3 captures x64 ranks x32 AIV1 cores x6 routed blocks.','Kernel/task duration, wait time, complete receive envelope and AIV_METADATA are separate measurements.','See CSV files for all64 ranks, per-iteration variation and per-tile block distributions.','Candidate revision: 64968df49582cbf2941121a5660bd6f46627250a.','Baseline macro0 reference revision: cace93c23b49dd91d9cdec49e59d297d7ab6abc2.',result['validation_scope'],result['comparison_design']]
 (output/'RESULTS.md').write_text('\n'.join(text)+'\n',encoding='utf-8')
 print(json.dumps(result,ensure_ascii=True))
if __name__=='__main__':main()
