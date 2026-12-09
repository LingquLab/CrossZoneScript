"""Read saved P4-A correctness failure; no device launch or replay."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
CODE=r'''
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v2/measurements-p4a-screen-v1/reduce8-mem-w32-o6')
b=json.loads((root/'benchmark-receipt.json').read_text())
p=root/'reduce8-mem-w32-o6-benchmark.log';lines=p.read_text(errors='replace').splitlines()
keys=['Mismatched','Greatest','Not equal','not equal','Tensor-likes','AssertionError','Traceback','File ','correctness','nan','inf']
selected=[]
for i,line in enumerate(lines):
 if any(k in line for k in keys):
  selected.append(dict(line=i+1,text=line[:360]))
  if len(selected)>=16:break
r=dict(read_only=True,device_launch=False,test_reexecuted=False,status=b.get('status'),active=b.get('active'),revision='780f97e3e21c4e84fe7252c6c615bdf5e824afd2',log_bytes=p.stat().st_size,evidence=selected,correctness_files=[x.name for x in root.glob('results/**/**correctness*')][:16])
s=json.dumps(r,separators=(',',':'))
while len(s.encode())>3900 and r['evidence']:
 r['evidence'].pop();s=json.dumps(r,separators=(',',':'))
print(s)
'''
q=subprocess.run([*ssh,'python3 -'],input=CODE,capture_output=True,text=True,timeout=90)
Path('p4a-failure-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Saved failure read failed'
assert len(q.stdout.encode())<=4096
print(q.stdout.strip())
