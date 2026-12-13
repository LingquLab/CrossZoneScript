"""Export only bounded saved matrix status and first errors; never rerun tests."""
import json
from transport import ROOT,jump

def main():
 source='''import json,pathlib
root=pathlib.Path(ROOT_VALUE);p=root/'benchmark-state.json'
r=dict(stage='saved_benchmark_compact_diagnostics',read_only=True,test_relaunched=False,state_exists=p.is_file())
if p.is_file():
 state=json.loads(p.read_text())
 r['saved_state']={k:state[k] for k in ['stage','pass_','active_run','test_started','observed_at_utc','error_type','error','postflight'] if k in state}
 r['completed_cases']=[{k:c[k] for k in ['branch','bs','mode','run_id','metrics','validated_rank_count','correctness','clock_alignment','trace_rank_count','total_native_events'] if k in c} for c in state.get('cases',[])]
 records=root/(str(state.get('active_run'))+'-records.json')
 if records.is_file():
  nodes=json.loads(records.read_text());r['node_results']=[]
  for n in nodes:
   failures=[row for row in n['rows'] if not row['pass_']]
   r['node_results'].append(dict(log=n['log'],errors=[e[-650:] for e in n['errors'][:2]],failed_rank_count=len(failures),first_failed_ranks=[dict(rank=row['rank'],stage=row['stage'],error=str(row.get('error',''))[-800:],error_type=row.get('error_type')) for row in failures[:2]]))
print(json.dumps(r))
'''.replace('ROOT_VALUE',repr(ROOT))
 print(json.dumps(jump(source,25)))

if __name__=='__main__':main()
