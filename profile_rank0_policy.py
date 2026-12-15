"""Enforce the user's Rank0-only native profiling policy in generated runtimes."""
import ast
from pathlib import Path


def apply(files):
    worker=files['worker.py']
    worker=worker.replace("timer=args.mode=='profile',", "timer=args.mode=='profile' and rank==0,")
    worker=worker.replace("timer=timing.allocate_timer('npu') if args.mode=='profile' else None", "timer=timing.allocate_timer('npu') if args.mode=='profile' and rank==0 else None")
    assert "timer=timing.allocate_timer('npu') if args.mode=='profile' and rank==0 else None" in worker
    assert "timer=args.mode=='profile' and rank==0," in worker
    files['worker.py']=worker
    source=(Path(__file__).parent/'podc_dataflag_compare/controller.py').read_text()
    tree=ast.parse(source);node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='summarize')
    base='\n'.join(source.splitlines()[node.lineno-1:node.end_lineno])
    extra=''' assert all(bool(row['timer'])==(mode=='profile' and row['rank']==0) for row in rows)
 r['profiling_scope']='rank0-only' if mode=='profile' else 'disabled'
 r['fast_start_enabled']=branch=='faststart'
 r['default_fast_start']=rows[0].get('fast_start_config',dict(pre_packets=8,send_cores=32,experts=1,chunks=1)) if branch=='faststart' else None
 if mode=='profile':
  row=next(item for item in rows if item['rank']==0)
  assert row['profile']['timer_protocol']==11 and row['trace_events']>0 and row['trace_zip_sha256']
  assert all('trace_zip' not in item and 'native_details' not in item for item in rows if item['rank']!=0)
  fixed={}
  for family in ['AIV_METADATA','AIC_METADATA_WAIT','AIC_END_SYNC','AIV_FINAL_CROSS_RANK_WAIT','AIV_OUTPUT_SYNC','AIV_FINAL_REDUCE_POLL']:
   values=[sample[family]['max_lane_us'] for sample in row['fixed_timer_rounds'] if family in sample]
   if values:fixed[family]=dict(mean_on_rank0_max_lane_us=statistics.mean(values),measured_rounds=len(values))
  details=row['native_details']
  r.update(trace_rank_count=1,trace_iteration=50,total_native_events=row['trace_events'],trace_zip_total_bytes=row['trace_zip_bytes'],
   reference_measured_call=dict(rank=0,host=HOSTS[0],profile=row['profile']),family_summary=row['profile']['families'],fixed_timer_50_rounds=fixed,
   native_reference_details={key:details[key] for key in ['origin','metadata_columns','metadata_by_core','fast_by_core','combine_window','blind_spots']},
   observed_fast_packets_final_round=sum(int(item[5]) for item in row['native_fixed_rounds'][-1]['fast']),
   semantics='Rank0-only native profiling; other ranks keep ordinary Event timing. No cross-rank trace or native-profile aggregation.')
'''
    assert base.count(' return r')==1
    replacement=base.replace(' return r',extra+' return r')
    current=files['controller.py'];node=next(n for n in ast.parse(current).body if isinstance(n,ast.FunctionDef) and n.name=='summarize')
    lines=current.splitlines(keepends=True)
    files['controller.py']=''.join(lines[:node.lineno-1])+replacement+'\n'+''.join(lines[node.end_lineno:])
    for name in ['worker.py','controller.py']:ast.parse(files[name],filename=name)
    return files
