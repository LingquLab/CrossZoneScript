"""CPU-only qualification build on the already selected pair; preserve official sources and host MPI."""
import base64
import json
from pathlib import Path
import sys

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
selected=json.loads((base/'selected-pair-v1.json').read_text(encoding='utf-8'))
assert selected['phase']=='PREPARED_PAIR'
nodes=[{k:r[k] for k in ('host','port','container','python','suffix')} for r in selected['selected']]
assert len(nodes)==2 and all(r['host']=='7.248.102.'+str(r['suffix']) for r in nodes)
node64=base64.b64encode((folder/'prepare_qualification_node.py').read_bytes()).decode()
remote='''import base64,concurrent.futures,io,json,shlex,subprocess,tarfile
from pathlib import Path
nodes=NODES
node64=NODE64
stage=Path('/dev/shm/tilexr-independent-qualification-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
def prepare(node):
 # Packaging reads the selected host's MPI installation; extraction/build occur only in the private container root.
 hostcode="""import base64,io,shlex,subprocess,sys,tarfile
from pathlib import Path
container=CONTAINER
python=PYTHON
node64=NODECODE
mpi=Path('/usr/local/mpi');assert (mpi/'bin/hydra_pmi_proxy').is_file()
blob=io.BytesIO()
with tarfile.open(fileobj=blob,mode='w:gz',dereference=True) as archive:
 for name in ['bin','lib','include']:archive.add(mpi/name,arcname=name)
assert len(blob.getvalue())<160*1024*1024
code='import base64;exec(base64.b64decode('+repr(node64)+'))'
p=subprocess.run(['docker','exec','-i',container,python,'-c',code],input=blob.getvalue(),capture_output=True,timeout=335)
sys.stdout.buffer.write(p.stdout)
if p.returncode and p.stderr:sys.stderr.buffer.write(p.stderr[-1000:])
raise SystemExit(p.returncode)
""".replace('CONTAINER',repr(node['container'])).replace('PYTHON',repr(node['python'])).replace('NODECODE',repr(node64))
 code='import base64;exec(base64.b64decode('+repr(base64.b64encode(hostcode.encode()).decode())+'))'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),
  'root@'+node['host'],'python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=370)
 (stage/('node-%d.stdout.log'%node['suffix'])).write_text(p.stdout)
 (stage/('node-%d.stderr.log'%node['suffix'])).write_text(p.stderr)
 try:r=json.loads(p.stdout)
 except ValueError:r=dict(status='MISSING_RECEIPT',errors=p.stderr.splitlines()[-3:])
 r.update(host=node['host'],remote_exit=p.returncode);return r
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(prepare,nodes))
record=dict(npu_started=False,nodes=rows,all_prepared=all(r.get('status')=='PREPARED' and r['remote_exit']==0 for r in rows))
(stage/'result.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
'''.replace('NODES',repr(nodes)).replace('NODE64',repr(node64))
compile(remote,'private-official-test-preparation','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=410))
path=base/'qualification-prepared-v1.json'
path.write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(path)
print(json.dumps(record))
if not record['all_prepared']:raise SystemExit(1)
