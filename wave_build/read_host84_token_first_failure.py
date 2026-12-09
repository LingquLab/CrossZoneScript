"""Bounded read-only diagnostic; no device launch or test replay."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code=r'''
import json,re
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-token-0238ebd-host84-check-v1')
result=dict(read_only=True,device_launch=False,test_reexecuted=False)
for name,path in [('task',root/'check-receipt.json'),('benchmark',root/'bs256/benchmark-receipt.json')]:
 if path.exists():
  d=json.loads(path.read_text());result[name]={k:d.get(k) for k in ('status','phase','active','error','process_observation','runs') if k in d}
logs=list((root/'bs256').glob('*benchmark.log'))
result['logs']=[]
for path in logs[:2]:
 lines=path.read_text(errors='replace').splitlines()
 hits=[i for i,s in enumerate(lines) if re.search(r'Tensor-likes|Mismatched|Greatest|check failed|test_combine.py|AssertionError|RuntimeError|SIG[A-Z]+',s)]
 selected=set()
 for i in hits[:28]:selected.update(range(max(0,i-2),min(len(lines),i+8)))
 result['logs'].append(dict(file=path.name,bytes=path.stat().st_size,lines=len(lines),evidence=[dict(line=i+1,text=lines[i][:450]) for i in sorted(selected)][:44]))
result['prepares']=[]
for p in sorted(root.glob('*/profile/prepare-receipt.json')):
 d=json.loads(p.read_text());result['prepares'].append(dict(case=p.parents[1].name,status=d.get('status'),phase=d.get('phase'),checks=d.get('checks',[])))
text=json.dumps(result,separators=(',',':'))
if len(text.encode())>9000:
 for l in result['logs']:l['evidence']=l['evidence'][:28]
 text=json.dumps(result,separators=(',',':'))
assert len(text.encode())<=9000;print(text)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=120)
Path('token-first-failure.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read-only diagnostic failed'
json.loads(q.stdout);print(q.stdout.strip())
