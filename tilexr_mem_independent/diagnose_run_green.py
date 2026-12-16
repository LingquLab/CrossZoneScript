"""Read the failed attempt's saved evidence and ownership; do not replay or launch anything."""
import base64
import json
from pathlib import Path
import sys

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
selected=json.loads((base/'selected-pair-v1.json').read_text(encoding='utf-8'))
nodes=[{k:r[k] for k in ('host','port','container','python','suffix')} for r in selected['selected']]
local={}
for name in ['qualification-run-v1.json']:
    p=base/name
    if p.exists():
        r=json.loads(p.read_text(encoding='utf-8'))
        local[name]={k:r[k] for k in ['phase','status','npu_started','cpu_mpi_status','error','cleanup','ended','selected'] if k in r}
remote='''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
nodes=NODES
root=Path('/dev/shm/tilexr-qualification-controller-4abdd6b8-v1')
controller={}
for name in ['status.json','result.json']:
 p=root/name
 if p.exists():
  r=json.loads(p.read_text())
  controller[name]={k:r[k] for k in ['phase','status','npu_started','cpu_mpi_status','error','cleanup','ended','selected'] if k in r}
for name in ['0-prepare.stdout.log','0-prepare.stderr.log','0-run.stdout.log','0-run.stderr.log']:
 p=root/name
 if not p.exists():continue
 text=p.read_text(errors='replace')
 row=dict(bytes=p.stat().st_size)
 try:
  r=json.loads(text)
  row.update({k:r[k] for k in ['exit','status','processes_passed','correctness_observed','mpi_tail'] if k in r})
  if 'ranks' in r:row['rank_records']=len(r['ranks'])
 except ValueError:row['tail']=[s[:300] for s in text.splitlines()[-6:]]
 controller[name]=row

def inspect(node):
 code="""import json,os
from pathlib import Path
result=dict(read_only=True,npu_started=False)
root=Path('/dev/shm/tilexr-qualification-master-4abdd6b8-v1')
result['master_root_exists']=root.exists()
for name in ['smoke-result.json','baseline-result.json','baseline-reservation.json']:
 p=root/name
 if p.exists():
  r=json.loads(p.read_text());item={k:r[k] for k in ['status','exit','processes_passed','correctness_observed','mpi_tail','started'] if k in r}
  if 'ranks' in r:item['rank_records']=len(r['ranks'])
  result[name]=item
for p in sorted(root.glob('*.log')):
 if p.name not in ['smoke-mpi.log','baseline-mpi.log'] and not p.name.startswith('setup-'):continue
 result[p.name]=dict(bytes=p.stat().st_size,tail=[s[:300] for s in p.read_text(errors='replace').splitlines()[-6:]])
owned=[]
run_ids={b'tilexr-4abdd6b8-tilexr-official-58to59-v1',b'tilexr-4abdd6b8-tilexr-independent-mem-58to59-v1'}
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:env=dict(v.split(b'=',1) for v in (p/'environ').read_bytes().split(b'\\0') if b'=' in v)
 except OSError:continue
 if env.get(b'TILEXR_TEST_RUN_ID') in run_ids and env.get(b'MEGAMOE_TEST_ROOT')==b'/dev/shm/tilexr-independent-mem-4abdd6b8-v1':owned.append(int(p.name))
result['owned_remaining']=len(owned)
print(json.dumps(result))
"""
 import base64
 wrapper='import base64;exec(base64.b64decode('+repr(base64.b64encode(code.encode()).decode())+'))'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),
  'root@'+node['host'],'python3 -c '+shlex.quote(wrapper)],capture_output=True,text=True,timeout=30)
 row=json.loads(p.stdout) if p.returncode==0 else dict(read_exit=p.returncode)
 row['host']=node['host'];return row
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(inspect,nodes))
print(json.dumps(dict(read_only=True,new_benchmark_started=False,controller=controller,nodes=rows)))
'''.replace('NODES',repr(nodes))
compile(remote,'read-only-native-run-diagnostic','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=55))
record['windows_records']=local
path=base/'diagnose-run-v1.json'
path.write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(path)
print(json.dumps(record))
