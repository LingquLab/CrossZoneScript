"""Inventory same-pod and cross-pod candidate hosts without starting NPUs."""
import base64,json,sys
from pathlib import Path
folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-mte3-pods-20261216');base.mkdir(exist_ok=True,parents=True)
remote='''from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json,shlex,subprocess
node64=NODE64
stage=Path('/dev/shm/tilexr-mte3-pods-inventory-4abdd6b8-v1');stage.mkdir(exist_ok=False)
def inspect(suffix):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p','2222' if suffix==53 else '22','root@7.248.102.'+str(suffix),'python3 -c '+shlex.quote(code)+' '+str(suffix)],capture_output=True,text=True,timeout=155)
 (stage/('node-%d.stdout.log'%suffix)).write_text(p.stdout);(stage/('node-%d.stderr.log'%suffix)).write_text(p.stderr)
 try:r=json.loads(p.stdout)
 except ValueError:r=dict(host='7.248.102.'+str(suffix),suffix=suffix,occupancy='unknown',read_exit=p.returncode,error=p.stderr[-200:])
 return r
with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(inspect,range(53,69)))
r=dict(read_only=True,npu_started=False,hosts=rows)
(stage/'result.json').write_text(json.dumps(r,indent=2));print(json.dumps(r))
'''.replace('NODE64',repr(base64.b64encode((folder/'inventory_node.py').read_bytes()).decode()))
compile(remote,'pod-inventory','exec')
r=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=360))
(base/'inventory-v1.json').write_text(json.dumps(r,indent=2),encoding='utf-8')
compact=dict(read_only=True,npu_started=False,hosts=[])
for row in r['hosts']:
 item={k:row[k] for k in ['host','pod','occupancy','read_exit','error','driver_version'] if k in row}
 item['environments']=[{k:e[k] for k in ['container','image_id','sdk','python','device_nodes'] if k in e} for e in row.get('environments',[])]
 compact['hosts'].append(item)
compact['evidence_saved']=str(base/'inventory-v1.json');print(json.dumps(compact))
