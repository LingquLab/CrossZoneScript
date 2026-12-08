"""Read staged diagnostic metrics and benchmark state, never replay."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
from pathlib import Path
import json
root=Path('/root/deepep-build-validation/ep16-wave-scalar-compute-trace-465ae5f-host81-bs128-v1')
p=root/'benchmark-receipt.json'
state=json.loads(p.read_text()) if p.is_file() else dict(status='NO_BENCHMARK_RECEIPT',root_exists=root.exists())
active=state.get('active')
if active and isinstance(active.get('pid'),int):active['process_exists']=(Path('/proc')/str(active['pid'])).exists()
reports=[]
for path in sorted((root/'results/direct').glob('rank-*/*diagnostic.json')):
 d=json.loads(path.read_text());reports.append(dict(file=path.name,**d))
totals={}
for report in reports:
 for stage in ['payload','expert','registered','output']:
  if stage not in report:continue
  row=report[stage];agg=totals.setdefault(stage,dict(ranks=0,mismatched=0,elements=0,nonfinite=0,max_abs=0))
  agg['ranks']+=1
  for key in ['mismatched','elements','nonfinite']:agg[key]+=row[key]
  if row['max_abs'] is not None:agg['max_abs']=max(agg['max_abs'],row['max_abs'])
log=root/'direct-benchmark.log';errors=[]
if log.is_file():errors=[s[:500] for s in log.read_text(errors='replace').splitlines() if any(t in s for t in ['AssertionError:', 'RuntimeError:', 'ImportError:', 'TypeError:', 'FileNotFoundError:'])][:10]
for report in reports:
 if 'inputs' in report:
  report['inbox_summary']=dict(rows=len(report['inputs']),mismatched=sum(r['mismatched'] for r in report['inputs']),max_abs=max((r['max_abs'] or 0 for r in report['inputs']),default=0))
  if report['rank'] not in [0,6]:report.pop('inputs')
summary=dict(read_only=True,device_launch=False,test_reexecuted=False,benchmark_status=state['status'],active=active,runs=state.get('runs'),diagnostic_records=len(reports),totals=totals,representative=[d for d in reports if d['rank'] in [0,6]],first_errors=errors)
print(json.dumps(summary,separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
assert q.returncode==0,'Staged diagnostic saved-state query failed'
print(q.stdout.strip())
