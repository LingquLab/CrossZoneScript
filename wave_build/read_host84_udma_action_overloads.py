"""Read action-parameter overload declarations, not defer-named functions."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code=r'''
import json,re
from pathlib import Path
sdk=Path('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/sdk')
r=dict(read_only=True,device_launch=False,public_declarations=[],contracts=[],implementation_signatures=[])
p=sdk/'include/device/gm2gm/engine/shmem_device_udma.h';lines=p.read_text().splitlines()
for i,line in enumerate(lines):
 if ('aclshmemx_defer_t' in line or 'aclshmemx_submit_t' in line or 'aclshmemx_submit_state_t' in line) and not line.strip().startswith(('*','//')):
  # Include preceding template/function name and at most nine lines per excerpt.
  start=max(0,i-6)
  for j in range(i-1,max(-1,i-8),-1):
   if 'template' in lines[j]:start=j;break
  end=min(len(lines),start+9)
  r['public_declarations'].append(dict(line=start+1,excerpt='\n'.join(lines[start:end])[:1100]))
for a,b in ((38,48),(60,69),(69,78)):
 r['contracts'].append(dict(line=a,excerpt='\n'.join(lines[a-1:b-1])[:1300]))
# Exact matching definitions: strip bodies, return only function signature.
p=sdk/'src/device/gm2gm/engine/shmem_device_udma.hpp';text=p.read_text()
pattern=re.compile(r'ACLSHMEM_DEVICE\s+void\s+(aclshmemx_udma(?:_qp)?_put_nbi)\s*\(([^{}]*?(?:aclshmemx_defer_t|aclshmemx_submit_t)[^{}]*?)\)\s*\{',re.S)
for match in pattern.finditer(text):
 r['implementation_signatures'].append(dict(line=text[:match.start()].count('\n')+1,signature=match.group(1)+'('+re.sub(r'\s+',' ',match.group(2))+')'))
r['public_declarations']=r['public_declarations'][:8];r['implementation_signatures']=r['implementation_signatures'][:6]
out=json.dumps(r,separators=(',',':'));assert len(out.encode())<=9500;print(out)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=120)
Path('udma-action-overloads.stderr.log').write_text(q.stderr);assert q.returncode==0,'Action overload read failed'
json.loads(q.stdout);print(q.stdout.strip())
