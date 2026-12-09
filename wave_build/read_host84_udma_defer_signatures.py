"""Bounded active SDK public defer/submit signatures and ordering constraints."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code=r'''
import json,re
from pathlib import Path
sdk=Path('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1/sdk')
r=dict(read_only=True,device_launch=False,files=[])
for relative in ('include/device/gm2gm/engine/shmem_device_udma.h','src/device/gm2gm/engine/shmem_device_udma.hpp'):
 p=sdk/relative;lines=p.read_text().splitlines();found=[]
 for i,line in enumerate(lines):
  # Public declarations and compact compile-time restrictions only.
  if re.search(r'\b(?:aclshmemx_\w*(?:defer|submit)\w*|aclshmemi_udma_require_defer_no_cqe|aclshmemx_udma_op_config_t)\b',line):
   if line.strip().startswith(('//','*')):continue
   start=i
   if i and lines[i-1].lstrip().startswith(('template','ACLSHMEM')):start=i-1
   stop=i+1
   while stop<min(len(lines),i+9) and not any(c in lines[stop-1] for c in (';','{')):stop+=1
   found.append(dict(line=start+1,excerpt='\n'.join(lines[start:stop])[:800]))
  elif relative.endswith('.h') and ('defer' in line.lower() or 'submit' in line.lower()):
   found.append(dict(line=i+1,excerpt=line.strip()[:220]))
 r['files'].append(dict(file=relative,matches=found[:12]))
# Discover batch state names in the public header, without exporting implementations.
p=sdk/'include/device/gm2gm/engine/shmem_device_udma.h'
text=p.read_text();r['batch_type_names']=sorted(set(re.findall(r'\b\w*(?:batch|aggregate|defer|submit)\w*\b',text,re.I)))[:35]
out=json.dumps(r,separators=(',',':'));assert len(out.encode())<=7500;print(out)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=120)
Path('udma-signatures.stderr.log').write_text(q.stderr);assert q.returncode==0,'Signature read failed'
json.loads(q.stdout);print(q.stdout.strip())
