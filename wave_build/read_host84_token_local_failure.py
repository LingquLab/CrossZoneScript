"""Read numerical error shape and exact harness frame after barrier candidate."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code=r'''
import json,re
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-token-739850c-host84-local-check-v3/bs256')
p=root/'token-4x4-bs256-benchmark.log';lines=p.read_text(errors='replace').splitlines()
r=dict(read_only=True,device_launch=False,test_reexecuted=False,revision='739850c38e55676057e8f68546634216f5b00044',log_bytes=p.stat().st_size)
r['synthetic_values']=[s[:1800] for s in lines if s.startswith('TOKEN_LOCAL_SYNTHETIC ')][:1]
r['numerical_errors']=[s[:350] for s in lines if any(k in s for k in ('check failed:','Mismatched elements:','Greatest absolute difference:','Greatest relative difference:'))][:16]
frames=[]
for i,s in enumerate(lines):
 if 'test_combine.py' in s and 'File ' in s:
  frames.append([x[:400] for x in lines[i:i+4]])
r['harness_frames']=frames[:5]
r['correctness_files']=len(list((root/'results').glob('*/rank-*/bs-*-correctness.json')))
state=json.loads((root/'benchmark-receipt.json').read_text());r['active']=state.get('active');r['status']=state.get('status')
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=5000;print(text)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=120)
Path('token-barrier-failure.stderr.log').write_text(q.stderr);assert q.returncode==0,'Read failed'
json.loads(q.stdout);print(q.stdout.strip())
