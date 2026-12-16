"""Read old URMA failure and availability for URMA, reverse MEM and POD1 tests."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ep16_smoke'))
from auth import run_jump

folder=Path(__file__).parent
diag64=base64.b64encode((folder.parent/'ep32_urma_probe/diagnose_v2_node.py').read_bytes()).decode()
source=(folder/'preflight_node.py').read_text().replace('__DIAG64__',diag64)
compile(source,'preflight_node','exec')
node64=base64.b64encode(source.encode()).decode()
remote='''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
node64=NODE64
def read(suffix):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),
  'python3 -c '+shlex.quote(code)+' '+str(suffix)],capture_output=True,text=True,timeout=70)
 if r.returncode:return dict(host='7.248.102.'+str(suffix),read_exit=r.returncode)
 return json.loads(r.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:rows=list(pool.map(read,[57,58,59,60,55,56]))
controllers=[]
for name in ['ep32-controller-4abdd6b8-urma-v2','ep-tilexr-foundation-controller-4abdd6b8-v1']:
 p=Path('/dev/shm')/name/'result.json'
 if p.exists():
  r=json.loads(p.read_text())
  controllers.append(dict(name=name,phase=r.get('phase'),status=r.get('status'),cleanup=r.get('cleanup')))
print(json.dumps(dict(read_only=True,npu_started=False,hosts=rows,prior_controllers=controllers)))
'''.replace('NODE64',repr(node64))
compile(remote,'preflight_jump','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=110))
destination=Path('D:/project/moegaMoePod/benchMark测试/transport-direction-20261216')
destination.mkdir(parents=True,exist_ok=True)
(destination/'preflight-v1.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(destination/'preflight-v1.json')
print(json.dumps(record))
