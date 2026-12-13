"""Recover saved matrix state and bounded failure excerpts without relaunching tests."""
import json
from transport import ROOT,jump

def main():
 source='''import json,pathlib
root=pathlib.Path(ROOT_VALUE);p=root/'benchmark-state.json'
r=dict(stage='saved_benchmark_diagnostics',read_only=True,test_relaunched=False,state_exists=p.is_file())
if p.is_file():
 state=json.loads(p.read_text());r['saved_state']=state
 active=state.get('active_run');records=root/(str(active)+'-records.json')
 if records.is_file():
  nodes=json.loads(records.read_text())
  r['node_results']=[dict(log=n['log'],errors=n['errors'],ranks=[dict(rank=row['rank'],stage=row['stage'],error=row.get('error'),error_type=row.get('error_type')) for row in n['rows'] if not row['pass_']]) for n in nodes]
print(json.dumps(r))
'''.replace('ROOT_VALUE',repr(ROOT))
 print(json.dumps(jump(source,25)))

if __name__=='__main__':main()
