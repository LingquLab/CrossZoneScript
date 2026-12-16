"""接续当前等待，从授权的四台机器中选择两台空闲主机复用既有发送用例。"""
import base64
import json
from pathlib import Path
import sys

folder = Path(__file__).parent
sys.path.insert(0, str(folder.parent/'ep16_smoke'))
from auth import run_jump

base = Path('D:/project/moegaMoePod/benchMark测试/tilexr-mte3-pods-20261216')
inventory = json.loads((base/'inventory-v1.json').read_text(encoding='utf-8'))
candidates = []
for suffix in [66, 67, 68, 65]:
    host = next(r for r in inventory['hosts'] if r['suffix'] == suffix)
    env = next(e for e in host['environments'] if e['container'] == 'megamoe_hzy_p257'
               and e['sdk'] == '/usr/local/Ascend/cann-9.3.0.P257'
               and e['device_nodes'] == list(range(8)))
    candidates.append(dict(host=host['host'], suffix=suffix, port=22,
                           container=env['container'], python=env['python'],
                           image_id=env['image_id']))
probe = (folder/'inventory_node.py').read_text(encoding='utf-8').split("p=subprocess.run(['docker','ps'")[0]
probe += '\nprint(json.dumps(row))\n'
compile(probe, 'pod2-occupancy-only', 'exec')
remote = '''import base64,json,shlex,subprocess,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
nodes=NODES
stage=Path('/dev/shm/tilexr-mte3-pod2any-select-4abdd6b8-v1');stage.mkdir(exist_ok=False)
old=Path('/dev/shm/tilexr-native-controller-mte3-pod2pair-65to66-v2')
result=dict(npu_started=False,selected=[],phase='WAITING_PRIOR_CONTROLLER')
def save():
 p=stage/'status.tmp';p.write_text(json.dumps(result));p.replace(stage/'status.json')
deadline=time.monotonic()+700
while True:
 completed=old/'result.json'
 if completed.exists():
  prior=json.loads(completed.read_text())
  if prior.get('npu_started'):
   result.update(phase='PRIOR_RUN_ALREADY_STARTED',prior=prior);save();print(json.dumps(result));raise SystemExit(0)
  assert prior.get('phase')=='WAITING_IDLE_WINDOW_ENDED','Prior controller failed before selection'
  break
 status=old/'status.json'
 if status.exists():result['prior_phase']=json.loads(status.read_text()).get('phase')
 if time.monotonic()>=deadline:
  result['phase']='PRIOR_CONTROLLER_STILL_PENDING';save();print(json.dumps(result));raise SystemExit(0)
 save();time.sleep(5)
def inspect(node):
 code='import base64;exec(base64.b64decode('+repr(PROBE64)+'))'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],'python3 -c '+shlex.quote(code)+' '+str(node['suffix'])],capture_output=True,text=True,timeout=35)
 if p.returncode:return dict(host=node['host'],suffix=node['suffix'],occupancy='unknown',read_exit=p.returncode)
 return json.loads(p.stdout)
result['phase']='WAITING_ANY_PAIR';deadline=time.monotonic()+300
while time.monotonic()<deadline:
 with ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(inspect,nodes))
 result['hosts']=[dict(host=r['host'],occupancy=r['occupancy']) for r in rows]
 available=[n for n,r in zip(nodes,rows) if r['occupancy']=='idle']
 if len(available)>=2:
  result.update(phase='PAIR_SELECTED',selected=available[:2]);break
 save();time.sleep(5)
else:result['phase']='WAITING_IDLE_WINDOW_ENDED'
save();(stage/'result.json').write_text(json.dumps(result));print(json.dumps(result))
'''.replace('NODES', repr(candidates)).replace('PROBE64', repr(base64.b64encode(probe.encode()).decode()))
compile(remote, 'pod2-any-selection', 'exec')
selection = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=1100))
(base/'pod2any-selection-v1.json').write_text(json.dumps(selection, indent=2), encoding='utf-8')
if selection['phase'] != 'PAIR_SELECTED':
    print(json.dumps(selection))
    raise SystemExit(0)
source = (folder/'run_pod2pair_green.py').read_text(encoding='utf-8')
begin = source.index("inventory=json.loads(")
end = source.index('prep=dict(', begin)
source = source[:begin] + "nodes=selection['selected']\n" + source[end:]
source = source.replace("deploy_name='tilexr-mte3-pod2pair-deploy-4abdd6b8-v%d'%ATTEMPT", "deploy_name='tilexr-mte3-pod2any-deploy-4abdd6b8-v1'")
source = source.replace("'deploy-pod2pair-v%d.json'%ATTEMPT", "'deploy-pod2any-v1.json'")
source = source.replace("name='mte3-pod2pair-65to66-v%d'%ATTEMPT", "name='mte3-pod2any-%dto%d-v1'%(nodes[0]['suffix'],nodes[1]['suffix'])")
source = source.replace('control_port=56400,comm_port=56500', 'control_port=56600,comm_port=56700')
exec(compile(source, 'selected-pod2-pair-run', 'exec'))
