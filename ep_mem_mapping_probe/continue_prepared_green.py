"""Resolve stale old receipts using live ownership, then run prepared artifacts."""
import base64
import json
from pathlib import Path
import runpy
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ep16_smoke'))
from auth import run_jump

folder = Path(__file__).parent
node64 = base64.b64encode((folder / 'check_prior_node.py').read_bytes()).decode()
remote = '''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
node64=NODE64
def inspect(i):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),'python3 -c '+shlex.quote(code)+' '+str(i)],capture_output=True,text=True,timeout=30)
 assert r.returncode==0,'Prior-run ownership check failed on node '+str(i)
 return json.loads(r.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
 rows=list(pool.map(inspect,range(4)))
controllers=[]
for version in [1,2]:
 root=Path('/dev/shm/ep32-controller-4abdd6b8-urma-v%d'%version)
 if not root.exists():continue
 p=root/'result.json'
 assert p.exists(),'Prior controller has no terminal receipt'
 r=json.loads(p.read_text())
 controllers.append(dict(version=version,phase=r.get('phase'),status=r.get('status'),cleanup=r.get('cleanup',[]),
  states=[dict(node=n.get('node'),status=n.get('status'),exit=n.get('exit'),supervisor_alive=n.get('supervisor_alive')) for n in r.get('states',[])]))
 if r.get('npu_started'):
  assert len(r.get('cleanup',[]))==4 and all(n['owned_remaining']==0 for n in r['cleanup'])
record=dict(nodes=rows,controllers=controllers,mapping_controller_exists=Path('/dev/shm/ep-mapping-controller-4abdd6b8-v1').exists(),read_only=True)
Path('/dev/shm/ep-mapping-prepare-4abdd6b8-v1/prior-ownership.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
'''.replace('NODE64', repr(node64))
record = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=70))
destination = Path('D:/project/moegaMoePod/benchMark测试/ep-mapping-20261216')
destination.mkdir(parents=True,exist_ok=True)
(destination / 'prior-ownership.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
assert not record['mapping_controller_exists'], 'Layout controller already exists; inspect it before replay'
assert all(not row['owned'] and not any(s['alive'] for s in row['supervisors']) for row in record['nodes']), 'Prior tagged process or supervisor is still alive'
for row in record['nodes'][:2]:
    state = row['layout']
    assert state['status'] == 'PREPARED' and state['build_exit'] == 0
    assert state['revision'] == '6c9b9f958487f308b5b5c06731c35eef2c19d862'
    assert not state['state_exists'] and not state['output_exists'], 'Layout attempt already started'
runpy.run_path(str(folder / 'run_green.py'),run_name='__main__')
