"""使用已准备的安装产物，从同一 pod 选择两台空闲机器执行固定版本 EP16。"""
import base64
import hashlib
import json
from pathlib import Path
import sys

folder = Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump

base = Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-samepod-20261216')
prepared = json.loads((base/'prepared-v1.json').read_text(encoding='utf-8'))
assert prepared['status']=='PREPARED' and prepared['revision']=='5b27f42a3d19402ca8abe612bbcf40c80fc8c7e0'
assert all(n['preflight_exit']==0 for n in prepared['nodes'] if n['ready16'])
supervisor = (folder/'supervisor.py').read_text(encoding='utf-8')
helper = (folder/'host_helper.py').read_text(encoding='utf-8').replace('__VALIDATE64__',base64.b64encode((folder/'validate_node.py').read_bytes()).decode())
controller = (folder/'controller.py').read_text(encoding='utf-8')
controller = controller.replace('__HELPER64__',base64.b64encode(helper.encode()).decode()).replace('__SUPERVISOR64__',base64.b64encode(supervisor.encode()).decode())
controller = controller.replace('__ATTEMPT__','1').replace('__ALLOW16__','True')
compile(controller,'gemm-samepod-controller','exec')
result = json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=1700))
output = base/'run-v1'
output.mkdir(exist_ok=False)
(output/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
if result.get('npu_started') and len(result.get('cleanup',[]))==2 and all(c['owned_remaining']==0 for c in result['cleanup']):
    collect = '''import base64,json,shlex,subprocess
from pathlib import Path
config=json.loads(Path('/dev/shm/gemm-ep16-samepod-4abdd6b8-run-v1/selected.json').read_text())
archives=[]
for index,node in enumerate(config['nodes']):
 command=shlex.join(['docker','exec',node['container'],'tar','-czf','-','-C',node['root']+'/ep16',config['output_name'],'logs/'+config['output_name']+'.log',config['output_name']+'-state.json'])
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],command],capture_output=True,timeout=60)
 assert p.returncode==0 and len(p.stdout)<48*1024*1024,'Result archive read failed'
 archives.append(dict(node=index,archive=base64.b64encode(p.stdout).decode()))
print(json.dumps(archives))
'''
    archives=json.loads(run_jump('python3 -',input_data=collect.encode(),timeout=140))
    result['archives']=[]
    for row in archives:
        data=base64.b64decode(row['archive']);path=output/('node%d.tgz'%row['node']);path.write_bytes(data)
        result['archives'].append(dict(path=str(path),bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
result['evidence_saved']=str(output/'result.json')
(output/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result))
raise SystemExit(0 if result.get('status')=='PASS' or result.get('phase')=='WAITING_IDLE_WINDOW_ENDED' else 1)
