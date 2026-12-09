"""Read exact batch state/action construction contracts from active SDK."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code=r'''
import json,re
from pathlib import Path
sdk=Path('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/sdk')
r=dict(read_only=True,device_launch=False,definitions=[],contracts=[])
for sub in ('include','src/device'):
 for p in (sdk/sub).rglob('*'):
  if not p.is_file() or p.suffix not in ('.h','.hpp'):continue
  lines=p.read_text(errors='replace').splitlines()
  for i,line in enumerate(lines):
   if re.search(r'(?:struct|class)\s+(?:aclshmemx_submit_state_t|aclshmemx_defer_t|aclshmemx_submit_t)\b',line):
    end=min(len(lines),i+9)
    r['definitions'].append(dict(file=str(p.relative_to(sdk)),line=i+1,excerpt='\n'.join(lines[i:end])[:1300]))
   if re.search(r'(?:aclshmemx_defer_t|aclshmemx_submit_t)\s*\(',line) and len(r['definitions'])<10:
    r['definitions'].append(dict(file=str(p.relative_to(sdk)),line=i+1,excerpt='\n'.join(lines[max(0,i-1):i+4])[:700]))
p=sdk/'include/device/gm2gm/engine/shmem_device_udma.h';lines=p.read_text().splitlines()
for start,end in ((72,81),(81,89)):
 r['contracts'].append(dict(line=start,excerpt='\n'.join(lines[start-1:end-1])[:1400]))
out=json.dumps(r,separators=(',',':'));assert len(out.encode())<=7000;print(out)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=120)
Path('udma-action-state.stderr.log').write_text(q.stderr);assert q.returncode==0,'State contract read failed'
json.loads(q.stdout);print(q.stdout.strip())
