"""Export completed original-pair cases and inspect POD1 device layout read-only."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ep16_smoke'))
from auth import run_jump

node64=base64.b64encode((Path(__file__).parent/'pod1_device_layout_node.py').read_bytes()).decode()
remote='''import concurrent.futures,json,shlex,subprocess
node64=NODE64
def read(suffix):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),
  'python3 -c '+shlex.quote(code)+' '+str(suffix)],capture_output=True,text=True,timeout=30)
 assert p.returncode==0,'Device layout reader failed on host '+str(suffix)
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,[55,56]))
print(json.dumps(dict(read_only=True,npu_started=False,pod1_devices=rows)))
'''.replace('NODE64',repr(node64))
compile(remote,'pod1_device_layout_read','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=50))
destination=Path('D:/project/moegaMoePod/benchMark测试/transport-direction-20261216')
p=destination/'original-state-v1.json'
if p.exists():
 original=json.loads(p.read_text(encoding='utf-8'))
 record['original_task']={k:original[k] for k in ['phase','current','benchmark_status','cases'] if k in original}
(destination/'partial-and-device-layout-v1.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(destination/'partial-and-device-layout-v1.json')
print(json.dumps(record))
