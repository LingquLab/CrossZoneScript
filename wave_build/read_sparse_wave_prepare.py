"""Read private Wave preparation evidence without rerunning any stage."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
from pathlib import Path
import json
root=Path('/root/deepep-build-validation/ep16-wave-sparse-f2d2240-host81-bs128-v1')
p=root/'prepare-receipt.json';assert p.is_file()
d=json.loads(p.read_text());phase=d.get('phase');log=root/(str(phase)+'.log')
if log.is_file():
 lines=log.read_text(errors='replace').splitlines()
 errors=[s[:500] for s in lines if any(t in s.lower() for t in ['error:', 'error at', 'runtimeerror:', 'importerror:', 'not found', 'no such file', 'mismatch'])]
 d['failure_log_errors']=errors[:12];d['log_lines']=len(lines)
d['read_only']=True;d['build_reexecuted']=False;d['benchmark_receipt_exists']=(root/'benchmark-receipt.json').is_file()
if d['benchmark_receipt_exists']:
 b=json.loads((root/'benchmark-receipt.json').read_text())
 active=b.get('active')
 if active and isinstance(active.get('pid'),int):active['process_exists']=(Path('/proc')/str(active['pid'])).exists()
 for value in b.get('correctness',{}).values():value.pop('model_errors',None)
 d['benchmark']=b
print(json.dumps(d,separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
assert q.returncode==0,'Private Wave saved diagnostic failed'
print(q.stdout.strip())
