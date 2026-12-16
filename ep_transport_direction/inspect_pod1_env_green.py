"""Read-only POD1 environment discovery while the original pair runs separately."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ep16_smoke'))
from auth import run_jump

node64=base64.b64encode((Path(__file__).parent/'inspect_pod1_env_node.py').read_bytes()).decode()
remote='''import concurrent.futures,json,shlex,subprocess
node64=NODE64
def read(suffix):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),
  'python3 -c '+shlex.quote(code)+' '+str(suffix)],capture_output=True,text=True,timeout=100)
 assert p.returncode==0,'POD1 environment reader failed on host '+str(suffix)
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,[55,56]))
print(json.dumps(dict(read_only=True,npu_started=False,hosts=rows)))
'''.replace('NODE64',repr(node64))
compile(remote,'pod1_environment_inventory','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=125))
destination=Path('D:/project/moegaMoePod/benchMark测试/transport-direction-20261216')
(destination/'pod1-current-environments.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(destination/'pod1-current-environments.json')
print(json.dumps(record))
