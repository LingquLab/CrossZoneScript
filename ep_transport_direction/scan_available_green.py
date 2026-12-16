"""Read-only rescan of previously authorized hosts; no device initialization."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ep16_smoke'))
from auth import run_jump

node64=base64.b64encode((Path(__file__).parent/'scan_available_node.py').read_bytes()).decode()
remote='''import concurrent.futures,json,shlex,subprocess
from datetime import datetime,timezone
node64=NODE64
def read(suffix):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','-p','2222' if suffix==53 else '22',
  'root@7.248.102.'+str(suffix),'python3 -c '+shlex.quote(code)+' '+str(suffix)],capture_output=True,text=True,timeout=85)
 if p.returncode:return dict(host='7.248.102.'+str(suffix),ssh_accessible=p.returncode!=255,read_exit=p.returncode)
 return dict(ssh_accessible=True,**json.loads(p.stdout))
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(read,range(53,69)))
print(json.dumps(dict(checked_at=datetime.now(timezone.utc).isoformat(),read_only=True,npu_started=False,hosts=rows)))
'''.replace('NODE64',repr(node64))
compile(remote,'authorized_host_rescan','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=380))
destination=Path('D:/project/moegaMoePod/benchMark测试/transport-direction-20261216')
(destination/'available-hosts-v1.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(destination/'available-hosts-v1.json')
print(json.dumps(record))
