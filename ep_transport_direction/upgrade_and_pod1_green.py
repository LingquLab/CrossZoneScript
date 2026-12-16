"""Prepare corrected independent runtimes, then the actual POD1 device fixture."""
import base64
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ep16_smoke'))
from auth import run_jump

folder=Path(__file__).parent
revision='8b37b233b275103144ac78492db2892a860a4d5f'
clone=Path(tempfile.mkdtemp(prefix='urma-verifier-fix-'))
git=['git','-c','core.autocrlf=false','-c','core.eol=lf']
p=subprocess.run(git+['clone','--depth','1','--branch','feat/ep32-mem-destination-probe',
 'https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git',str(clone)],capture_output=True,timeout=120)
assert p.returncode==0,'Corrected probe clone failed'
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=clone,text=True).strip()==revision
files={}
for subdir in ['tests/ep32_urma_probe','tests/ep_mem_mapping_probe']:
 for p in (clone/subdir).iterdir():
  if p.is_file():files[str(p.relative_to(clone)).replace('\\','/')]=p.read_text(encoding='utf-8')
header='deep_gemm/include/deep_gemm/ep16_send.hpp';files[header]=(clone/header).read_text(encoding='utf-8')
node64=base64.b64encode((folder/'upgrade_runtime_node.py').read_bytes()).decode()
remote='''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
node64=NODE64
payload=PAYLOAD
stage=Path('/dev/shm/ep-transport-prepare-4abdd6b8-v2');stage.mkdir(exist_ok=False)
def upgrade(suffix):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 command=shlex.join(['docker','exec','-i','deepep_test','/usr/local/python3.12.13/bin/python3','-c',code,str(suffix)])
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),command],input=payload,capture_output=True,text=True,timeout=110)
 (stage/('upgrade-%d.stdout.log'%suffix)).write_text(p.stdout)
 (stage/('upgrade-%d.stderr.log'%suffix)).write_text(p.stderr)
 try:row=json.loads(p.stdout)
 except ValueError:row=dict(host='7.248.102.'+str(suffix),status='NO_UPGRADE_RECEIPT',errors=p.stderr.splitlines()[-4:])
 row['remote_exit']=p.returncode
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(upgrade,[57,58]))
ready=all(r.get('status')=='PREPARED' and r['remote_exit']==0 for r in rows)
record=dict(npu_started=False,nodes=rows,all_prepared=ready)
if ready:
 export="""import sys,tarfile
from pathlib import Path
root=Path('/dev/shm/ep-transport-4abdd6b8-v2')
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',dereference=True) as archive:
 for name in ['src','site','mem','urma16','urma32','manifest.json','cpu_check.py']:
  archive.add(root/name,arcname=name)
"""
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',
  'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -'],input=export.encode(),capture_output=True,timeout=80)
 assert p.returncode==0,'Corrected private runtime packaging failed'
 (stage/'bundle.tgz').write_bytes(p.stdout)
 probe="from pathlib import Path;print(Path('/dev/shm/ep-transport-4abdd6b8-v2/manifest.json').read_text())"
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',
  shlex.join(['docker','exec','deepep_test','/usr/local/python3.12.13/bin/python3','-c',probe])],capture_output=True,text=True,timeout=20)
 assert p.returncode==0
 record['build']=json.loads(p.stdout)
(stage/'result.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
'''.replace('NODE64',repr(node64)).replace('PAYLOAD',repr(json.dumps(dict(revision=revision,files=files))))
compile(remote,'corrected_runtime_upgrade','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=240))
destination=Path('D:/project/moegaMoePod/benchMark测试/transport-direction-20261216')
(destination/'corrected-prepared-v2.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
if not record['all_prepared']:
 print(json.dumps(record));raise SystemExit(1)
runpy.run_path(str(folder/'prepare_pod1_fixture_green.py'),run_name='__main__')
