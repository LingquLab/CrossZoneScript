"""Read saved BS256 progress and owned PID existence; never rerun tests."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
from pathlib import Path
import json
root=Path('/root/deepep-build-validation/ep16-wave-clockfix-772ff7d-host79-bs256-v1')
p=root/'benchmark-receipt.json'
if not p.is_file():
 print(json.dumps(dict(read_only=True,device_launch=False,status='NO_BENCHMARK_RECEIPT')));raise SystemExit(0)
d=json.loads(p.read_text());active=d.get('active')
if active and isinstance(active.get('pid'),int):
 proc=Path('/proc')/str(active['pid']);active['process_exists']=proc.exists()
 try:active['references_root']=str(root).encode() in (proc/'cmdline').read_bytes()
 except OSError:active['references_root']=False
for value in d.get('correctness',{}).values():
 errors=[v for v in value.pop('model_errors',[]) if v]
 if errors:value['model_error_max_abs']=max(v['max_abs'] for v in errors)
phase=d.get('phase');log=root/(str(phase)+'-benchmark.log')
if log.is_file():
 lines=log.read_text(errors='replace').splitlines();d['log_lines']=len(lines)
 d['saved_errors']=[s[:500] for s in lines if any(t in s for t in ['RuntimeError:','AssertionError:','ValueError:','error:'])][:10]
d['read_only']=True;d['test_reexecuted']=False
print(json.dumps(d,separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
assert q.returncode==0,'Saved BS256 state query failed'
print(q.stdout.strip())
