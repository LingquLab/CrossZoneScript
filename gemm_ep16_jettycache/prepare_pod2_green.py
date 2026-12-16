"""检查两个 pod 的环境，并为同 pod 内的 EP16 完整 benchmark 准备私有副本。"""
import base64
import json
from pathlib import Path
import sys

folder = Path(__file__).parent
sys.path.insert(0, str(folder.parent/'ep16_smoke'))
from auth import run_jump

payload = (folder/'source_payload.json').read_text(encoding='utf-8')
probe64 = base64.b64encode((folder.parent/'tilexr_mte3_pods/inventory_node.py').read_bytes()).decode()
prepare64 = base64.b64encode((folder/'prepare_node.py').read_bytes()).decode()
export = '''import sys,tarfile
from pathlib import Path
root=Path('/dev/shm/gemm-ep16-jettycache-build-4abdd6b8-v1')
assert (root/'revision.txt').read_text().strip()=='1df84331f0cb5349e7944068a254dc84d6bbf58a'
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',dereference=True) as archive:
 archive.add(root/'src/deep_gemm',arcname='ep16/src/deep_gemm',filter=lambda m: None if '__pycache__' in m.name or m.name.endswith('.pyc') else m)
 archive.add(root/'src/tests/ep16_send/vendor',arcname='ep16/src/tests/ep16_send/vendor')
 archive.add((root/'site').resolve(),arcname='ep16/site',filter=lambda m: None if '__pycache__' in m.name or m.name.endswith('.pyc') else m)
'''
remote = '''import base64,io,json,shlex,subprocess,tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
stage=Path('/dev/shm/gemm-ep16-jettycache-pod2-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
def ssh(node,command,**kwargs):
 return subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],command],**kwargs)
def inventory(suffix):
 node=dict(host='7.248.102.'+str(suffix),suffix=suffix,port=2222 if suffix==53 else 22)
 code='import base64;exec(base64.b64decode('+repr(PROBE64)+'))'
 p=ssh(node,'python3 -c '+shlex.quote(code)+' '+str(suffix),capture_output=True,text=True,timeout=155)
 if p.returncode:return dict(**node,occupancy='unknown',read_exit=p.returncode,environments=[])
 return json.loads(p.stdout)
with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(inventory,[66,68]))
(stage/'inventory.json').write_text(json.dumps(rows,indent=2))
nodes=[]
for row in rows:
 matching=[e for e in row.get('environments',[]) if e['sdk']=='/usr/local/Ascend/cann-9.3.0.P257' and e['device_nodes']==list(range(8)) and e.get('image_id')]
 matching.sort(key=lambda e:e['container']!='megamoe_hzy_p257')
 if matching:
  e=matching[0];nodes.append(dict(host=row['host'],suffix=row['suffix'],port=row['port'],pod=row['pod'],container=e['container'],python=e['python'],image_id=e['image_id']))
assert any(sum(n['pod']==pod for n in nodes)>=2 for pod in ['pod1','pod2']),'No compatible same-pod pair'
code='import base64;exec(base64.b64decode('+repr(EXPORT64)+'))'
command=shlex.join(['docker','exec','deepep_test','/usr/local/python3.12.13/bin/python3','-c',code])
p=ssh(dict(host='7.248.102.57',port=22),command,capture_output=True,timeout=90)
assert p.returncode==0 and len(p.stdout)<384*1024*1024,'Original prepared native package unavailable'
with tarfile.open(fileobj=io.BytesIO(p.stdout),mode='r:gz') as old, tarfile.open(stage/'package.tgz',mode='w:gz') as new:
 for member in old:new.addfile(member,old.extractfile(member) if member.isfile() else None)
 content=PAYLOAD.encode();member=tarfile.TarInfo('source_payload.json');member.size=len(content);new.addfile(member,io.BytesIO(content))
blob=(stage/'package.tgz').read_bytes()
def prepare(node):
 check=ssh(node,shlex.join(['docker','inspect','--format','{{.Image}}',node['container']]),capture_output=True,text=True,timeout=15)
 assert check.returncode==0 and check.stdout.strip()==node['image_id'],'Container image changed'
 code='import base64;exec(base64.b64decode('+repr(PREPARE64)+'))'
 command=shlex.join(['docker','exec','-i',node['container'],node['python'],'-c',code,str(node['suffix'])])
 p=ssh(node,command,input=blob,capture_output=True,timeout=230)
 (stage/('node-%d.stdout.log'%node['suffix'])).write_bytes(p.stdout);(stage/('node-%d.stderr.log'%node['suffix'])).write_bytes(p.stderr)
 try:r=json.loads(p.stdout)
 except ValueError:r=dict(ready16=False,preflight_exit=p.returncode,error='Preparation receipt missing')
 return dict(node,**r)
with ThreadPoolExecutor(max_workers=4) as pool:prepared=list(pool.map(prepare,nodes))
result=dict(revision='1df84331f0cb5349e7944068a254dc84d6bbf58a',npu_started=False,nodes=prepared,
 eligible_pods=[pod for pod in ['pod1','pod2'] if sum(n.get('ready16',False) and n['pod']==pod for n in prepared)>=2],
 inventory=[dict(host=r['host'],occupancy=r['occupancy']) for r in rows])
result['status']='PREPARED' if result['eligible_pods'] else 'PREPARATION_FAILED'
(stage/'prepared.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''.replace('PROBE64',repr(probe64)).replace('PREPARE64',repr(prepare64)).replace('EXPORT64',repr(base64.b64encode(export.encode()).decode())).replace('PAYLOAD',repr(payload))
compile(remote, 'gemm-samepod-cpu-prepare', 'exec')
record = json.loads(run_jump('python3 -', input_data=remote.encode(), timeout=850))
base = Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-jettycache-20261216')
base.mkdir(parents=True, exist_ok=True)
(base/'prepared-pod2-v1.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
for node in record['nodes']:
    node.pop('source_sha256',None)
record['evidence_saved']=str(base/'prepared-pod2-v1.json')
print(json.dumps(record))
raise SystemExit(0 if record['status']=='PREPARED' else 1)
