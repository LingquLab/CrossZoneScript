"""Inspect prerequisites for the selected pair without starting any NPU process."""
import base64
import json
from pathlib import Path
import sys

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
selected=json.loads((base/'selected-pair-v1.json').read_text(encoding='utf-8'))
assert selected['phase']=='PREPARED_PAIR' and len(selected['selected'])==2
nodes=[{k:n[k] for k in ('host','port','container','suffix')} for n in selected['selected']]
assert all(n['suffix'] in range(53,69) and n['host']=='7.248.102.'+str(n['suffix']) for n in nodes)
code64=base64.b64encode((folder/'qualification_details_node.py').read_bytes()).decode()
remote='''import concurrent.futures,json,shlex,subprocess
nodes=NODES
code64=CODE64
def inspect(node):
 code='import base64;exec(base64.b64decode('+repr(code64)+'))'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],
  'python3 -c '+shlex.quote(code)+' '+shlex.quote(node['container'])],capture_output=True,text=True,timeout=50)
 result=json.loads(p.stdout) if p.returncode==0 else dict(query_exit=p.returncode)
 result['host']=node['host'];return result
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(inspect,nodes))
print(json.dumps(dict(read_only=True,npu_started=False,nodes=rows)))
'''.replace('NODES',repr(nodes)).replace('CODE64',repr(code64))
compile(remote,'selected-pair-qualification-details','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=75))
path=base/'qualification-prerequisites-v1.json'
path.write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(path)
print(json.dumps(record))
