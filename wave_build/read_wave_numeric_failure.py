"""Read bounded traceback locations and mismatch magnitudes; no execution."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
from pathlib import Path
import json
root=Path('/root/deepep-build-validation/ep16-wave-jitfix-465ae5f-host81-bs128-v1')
lines=(root/'direct-benchmark.log').read_text(errors='replace').splitlines()
rows=[]
for line in lines:
 if line.startswith('[rank0]') or line.startswith('[rank6]'):
  if any(t in line for t in ['File "','Mismatched elements','Greatest absolute','Greatest relative','assert_close','AssertionError:','agree_check','check_dispatch','benchmark_graph','prepare_wave','Traceback','expected','actual']):rows.append(line[:700])
files=[str(p.relative_to(root/'results/direct')) for p in (root/'results/direct').rglob('*.json')][:30]
print(json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,traceback_and_metrics=rows[:65],result_files=files),separators=(',',':')))
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
assert q.returncode==0,'Numerical saved diagnostic failed'
print(q.stdout.strip())
