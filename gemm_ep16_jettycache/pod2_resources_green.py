"""只读查询 pod2 四台主机的设备占用，并核对当前 pod1 控制器状态。"""
import base64
import json
from pathlib import Path
import sys

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
source=(folder.parent/'tilexr_mte3_pods/inventory_node.py').read_text(encoding='utf-8')
source=source.split("p=subprocess.run(['docker','ps'")[0]+'\nprint(json.dumps(row))\n'
compile(source,'pod2-occupancy','exec')
remote='''import base64,json,shlex,subprocess,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
def inspect(suffix):
 code='import base64;exec(base64.b64decode('+repr(PROBE64)+'))'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),'python3 -c '+shlex.quote(code)+' '+str(suffix)],capture_output=True,text=True,timeout=35)
 try:r=json.loads(p.stdout)
 except ValueError:r=dict(host='7.248.102.'+str(suffix),occupancy='unknown',read_exit=p.returncode)
 return r
with ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(inspect,[65,66,67,68]))
result=dict(read_only=True,npu_started=False,new_benchmark_started=False,checked_at_epoch=time.time(),hosts=rows)
result['idle_hosts']=[r['host'] for r in rows if r['occupancy']=='idle']
p=Path('/dev/shm/gemm-ep16-jettycache-4abdd6b8-run-v1/status.json')
if p.exists():
 r=json.loads(p.read_text());result['current_task']={k:r[k] for k in ['phase','status','npu_started','hosts','pod','cleanup','performance_contended','rank0_summary'] if k in r}
print(json.dumps(result))
'''.replace('PROBE64',repr(base64.b64encode(source.encode()).decode()))
compile(remote,'read-pod2-occupancy','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=65))
base=Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-jettycache-20261216')
path=base/'pod2-occupancy-v1.json';path.write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(path);print(json.dumps(record))
