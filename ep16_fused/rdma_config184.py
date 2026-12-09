import json,subprocess
from transport import find_ssh
CODE=r'''
import json,pathlib,re,subprocess
base=pathlib.Path('/root/deepep-build-validation');root=base/'ep16-fused-rdma-a2c66dc-host184-v1';out={'host':'90.90.93.184','read_only':True,'sdk':[],'transport_selection':[],'loaded_libraries':[]}
for source in [root/'source-v2',base/'ep16-p2p3-native212-host184-bs256-v1/p2-build-clean-v1/wave-source']:
 p=source/'csrc/runtime/session.cpp'
 if p.exists():
  lines=p.read_text().splitlines();matches=[{'line':i+1,'text':x.strip()[:300]} for i,x in enumerate(lines) if 'ACLSHMEM_DATA_OP_' in x or 'aclshmemx_set_qp_num' in x]
  out['transport_selection'].append({'source':str(source),'matches':matches[:8]})
sdk=base/'ep16-p2p3-native212-host184-bs256-v1/sdk'
for p in sdk.glob('*json'):
 d=json.loads(p.read_text());out['sdk'].append({'file':str(p),'identity':d})
for p in (root/'ll-st-bs32-m256-clock-v1/output').rglob('loaded_rank_000.json'):
 d=json.loads(p.read_text());out['loaded_libraries'].append({'file':str(p),'data':d})
 if len(out['loaded_libraries'])>=1:break
for path in ['/usr/local/Ascend/driver/version.info','/usr/local/Ascend/cann-9.3.0/version.cfg']:
 p=pathlib.Path(path)
 if p.is_file():out[path]=p.read_text()[:2200]
text=json.dumps(out,separators=(',',':'));assert len(text.encode())<24000;print(text)
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=CODE,text=True,capture_output=True,timeout=60)
assert p.returncode==0,p.stderr[-1200:]
print(p.stdout.strip())
