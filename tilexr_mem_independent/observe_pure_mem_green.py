"""Read current qualification/native checkpoints without affecting running processes."""
import base64
import json
from pathlib import Path
import sys

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
selected=json.loads((base/'selected-pair-v1.json').read_text(encoding='utf-8'))
nodes=[{k:n[k] for k in ('host','port','container','python','suffix')} for n in selected['selected']]
nodes.append(dict(host='7.248.102.57',port=22,suffix=57))
remote='''from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import base64,json,shlex,subprocess,time
nodes=NODES
record=dict(read_only=True,new_benchmark_started=False,controllers=[])
for name in ['tilexr-qualification-controller-4abdd6b8-v3','tilexr-native-controller-tilexr-independent-mem-58to59-v1']:
 root=Path('/dev/shm')/name
 row=dict(name=name,exists=root.exists())
 for filename in ['status.json','result.json']:
  p=root/filename
  if not p.exists():continue
  try:r=json.loads(p.read_text())
  except ValueError:row[filename]=dict(phase='STATE_WRITE_IN_PROGRESS');continue
  row[filename]={k:r[k] for k in ('phase','status','npu_started','cpu_mpi_status','error','ranks_verified','cases','cleanup','ended','performance_contended') if k in r}
  row[filename]['age_seconds']=round(time.time()-p.stat().st_mtime,1)
  if r.get('phase')=='WAITING_IDLE':
   row[filename]['occupancy']=[dict(idle=d['idle'],known=d['known'],busy=[x['device'] for x in d['devices'] if x['state']=='busy']) for d in r.get('latest_devices',[])]
 record['controllers'].append(row)

def read_node(node):
 host_code="""import json
from pathlib import Path
r=dict(read_only=True)
root=Path('/dev/shm/tilexr-qualification-master-4abdd6b8-v3')
for filename in ['smoke-result.json','baseline-result.json']:
 p=root/filename
 if p.exists():
  data=json.loads(p.read_text());item={k:data[k] for k in ['status','exit','correctness_observed','processes_passed','mpi_tail'] if k in data}
  item['rank_records']=len(data.get('ranks',[]));r[filename]=item
args=[]
for p in sorted(root.glob('launcher-args-*.json'))[:2]:
 data=json.loads(p.read_text());args.append(data[:6])
if args:r['launcher_arguments']=args
for filename in ['smoke-mpi.log','baseline-mpi.log']:
 p=root/filename
 if p.exists():r[filename]=dict(bytes=p.stat().st_size,tail=[s[:250] for s in (p.read_text(errors='replace').splitlines()[:8]+p.read_text(errors='replace').splitlines()[-4:])])
print(json.dumps(r))
"""
 wrapper='import base64;exec(base64.b64decode('+repr(base64.b64encode(host_code.encode()).decode())+'))'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),
   'root@'+node['host'],'python3 -c '+shlex.quote(wrapper)],capture_output=True,text=True,timeout=25)
 r=json.loads(p.stdout) if p.returncode==0 else dict(read_exit=p.returncode)
 r['host']=node['host'];return r
with ThreadPoolExecutor(max_workers=2) as pool:record['nodes']=list(pool.map(read_node,nodes))
coordinator_probe="import json;from pathlib import Path;print(json.dumps(dict(mpi=Path('/usr/local/mpi/bin/mpiexec').is_file())))"
command='python3 -c '+shlex.quote(coordinator_probe)
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',command],capture_output=True,text=True,timeout=15)
record['coordinator57']=json.loads(p.stdout) if p.returncode==0 else dict(read_exit=p.returncode)
print(json.dumps(record))
'''.replace('NODES',repr(nodes))
compile(remote,'observe-current-pure-tilexr-run','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=50))
path=base/'observation-v3.json'
path.write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(path)
print(json.dumps(record))
