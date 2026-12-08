"""Read candidate compile/benchmark receipts without replaying tests."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-perf-ab-3be6396-host81-bs128-v1')
report=dict(read_only=True,device_launch=False,test_reexecuted=False,root_exists=root.exists(),cases=[])
p=root/'prepare-receipt.json'
if p.is_file():report['prepare']=json.loads(p.read_text())
for variant in ['join','batch']:
 p=root/variant/'benchmark-receipt.json'
 if not p.is_file():
  report['cases'].append(dict(variant=variant,status='NOT_LAUNCHED'));continue
 row=json.loads(p.read_text());row['variant']=variant
 for value in row.get('correctness',{}).values():value.pop('model_errors',None)
 active=row.get('active')
 if active and isinstance(active.get('pid'),int):active['process_exists']=(Path('/proc')/str(active['pid'])).exists()
 report['cases'].append(row)
print(json.dumps(report,separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
Path('perf-ab-saved.stdout.log').write_text(q.stdout);Path('perf-ab-saved.stderr.log').write_text(q.stderr)
assert q.returncode==0 and len(q.stdout.encode())<25000
print(q.stdout.strip())
