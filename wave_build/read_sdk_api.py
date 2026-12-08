"""Read-only classify SDK API and CANN event declarations; no compilation."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
from pathlib import Path
import json,re
host=HOST
sdk=Path('/root/deepep-build-validation/polish-host81-frozenA-env-v1/sdk') if host.endswith('.81') else Path('/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem')
cann=Path('/usr/local/Ascend/cann-9.3.0') if host.endswith('.81') else Path('/usr/local/Ascend/cann-9.2.T101')
features=['aclshmemx_udma_op_config_t','aclshmem_udma_config_t','aclshmemx_udma_qp_put_nbi','aclshmemi_udma_copy_wqe_from_ub_async','ACLSHMEMX_UDMA_ODR_RO','aclshmemi_udma_fill_sqe_base_ctx']
rows=[]
for f in list((sdk/'include').rglob('*udma*'))+list((sdk/'src').rglob('*udma*')):
 if not f.is_file():continue
 t=f.read_text(errors='replace')
 found={name:bool(name in t) for name in features}
 if any(found.values()):rows.append(dict(file=str(f),symbols=found))
events=[]
for folder in [cann/'compiler/tikcpp',cann/'include']:
 for f in folder.rglob('*.h'):
  if not any(x in f.name for x in ['common','type','struct','event']):continue
  t=f.read_text(errors='replace')
  if 'EVENT_ID0' not in t:continue
  names=sorted(set(re.findall(r'\bEVENT_ID\d+\b',t)))
  if names:events.append(dict(file=str(f),names=names))
  if len(events)>=4:break
 if len(events)>=4:break
root=Path('/root/deepep-build-validation/ep16-wave-compile-a57b7f0-host'+host.rsplit('.',1)[1]+'-v1')
errors=[]
f=root/'ep16_wave_0-pi1.log'
if f.is_file():
 for line in f.read_text(errors='replace').splitlines():
  if 'error:' in line and len(errors)<12:errors.append(line.strip()[:420])
manifest=json.loads((sdk/'deepep-sdk.json').read_text())
print(json.dumps(dict(host=host,read_only=True,device_launch=False,api=rows[:12],events=events,first_errors=errors,sdk_build=manifest.get('build',{})),separators=(',',':')))
'''
def read(host):
 code='HOST='+repr(host)+'\n'+CODE
 q=subprocess.run([*find_ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=120)
 assert q.returncode==0,'SDK API query failed'
 return json.loads(q.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,['90.90.93.81','90.90.93.188']))
text=json.dumps(dict(read_only=True,device_launch=False,environments=rows),separators=(',',':'));assert len(text.encode())<18000
print(text)
