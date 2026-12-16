"""Capture actual kernel row addresses for receiver local devices 0 and 4 in a new verified reproduction."""
import base64
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
selection=json.loads((base/'new-machines-selected-v1.json').read_text(encoding='utf-8'))
assert selection['phase']=='PREPARED_PAIR'
nodes=[{k:n[k] for k in ['host','suffix','port','container','python']} for n in selection['selected']]
assert [n['suffix'] for n in nodes]==[59,60]
prior=json.loads((base/'tilexr-newhosts-mem-59to60-v1/run.json').read_text(encoding='utf-8'))
assert prior['status']=='PASS' and len(prior['cleanup'])==2 and all(c['owned_remaining']==0 for c in prior['cleanup'])
revision='4c070bcd6b3436bed5c23ab93953a0c8c95143d6'
git=['git','-c','core.autocrlf=false','-c','core.eol=lf']
clone=Path(tempfile.mkdtemp(prefix='tilexr-row-addresses-'))
p=subprocess.run(git+['clone','--depth','1','--branch','feat/independent-mem-peer-probe-4abdd6b8',
    'https://github.com/LingquLab/TileXR.git',str(clone)],capture_output=True,timeout=120)
assert p.returncode==0,'Address instrumentation source fetch failed'
if subprocess.check_output(git+['rev-parse','HEAD'],cwd=clone,text=True).strip()!=revision:
    p=subprocess.run(git+['fetch','--depth','1','origin',revision],cwd=clone,capture_output=True,timeout=90);assert p.returncode==0
    p=subprocess.run(git+['checkout','--detach',revision],cwd=clone,capture_output=True,timeout=30);assert p.returncode==0
files={name:(clone/'tests/memory/peer_send'/name).read_text(encoding='utf-8') for name in ['host.cpp','contract.h']}
payload=json.dumps(dict(revision=revision,files=files,base_sha256=selection['selected'][0]['deployment']['sha256']))
node64=base64.b64encode((folder/'prepare_address_node.py').read_bytes()).decode()
remote='''from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json,shlex,subprocess
nodes=NODES
payload=PAYLOAD
node64=NODE64
stage=Path('/dev/shm/tilexr-addresses-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
def prepare(node):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 command=shlex.join(['docker','exec','-i',node['container'],node['python'],'-c',code])
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),
  'root@'+node['host'],command],input=payload,capture_output=True,text=True,timeout=100)
 (stage/('node-%d.stdout.log'%node['suffix'])).write_text(p.stdout)
 (stage/('node-%d.stderr.log'%node['suffix'])).write_text(p.stderr)
 try:r=json.loads(p.stdout)
 except ValueError:r=dict(status='MISSING_RECEIPT',errors=p.stderr.splitlines()[-3:])
 r.update(host=node['host'],remote_exit=p.returncode);return r
with ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(prepare,nodes))
result=dict(npu_started=False,nodes=rows,all_prepared=all(r.get('status')=='PREPARED' and r['remote_exit']==0 for r in rows))
(stage/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''.replace('NODES',repr(nodes)).replace('PAYLOAD',repr(payload)).replace('NODE64',repr(node64))
compile(remote,'prepare-address-printing-host','exec')
preparation=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=145))
(base/'address-prepare-v1.json').write_text(json.dumps(preparation,indent=2),encoding='utf-8')
if not preparation['all_prepared']:print(json.dumps(preparation));raise SystemExit(1)
assert preparation['nodes'][0]['sha256']==preparation['nodes'][1]['sha256']
name='tilexr-addresses-59to60-v1'
config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,root='/dev/shm/tilexr-addresses-4abdd6b8-v1',
    revision=revision,sha256=preparation['nodes'][0]['sha256'],nodes=nodes,master=nodes[0]['host'],
    control_port=52690,comm_port=52700,domain=37,sender_rank=0,qualification_skipped_by_user=True)
supervisor=(folder/'native_supervisor.py').read_text().replace('__CONFIG__',repr(config));compile(supervisor,'address-supervisor','exec')
config['supervisor64']=base64.b64encode(supervisor.encode()).decode()
helper=(folder/'native_host_helper.py').read_text().replace('__CONFIG__',repr(config));compile(helper,'address-helper','exec')
config['helper64']=base64.b64encode(helper.encode()).decode()
controller=(folder/'native_controller.py').read_text().replace('__CONFIG__',repr(config))
controller=controller.replace('deadline=time.monotonic()+900','deadline=time.monotonic()+300');compile(controller,'address-controller','exec')
output=base/name;output.mkdir(exist_ok=False)
(output/'config.json').write_text(json.dumps({k:v for k,v in config.items() if not k.endswith('64')},indent=2),encoding='utf-8')
run=json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=1030))
(output/'run.json').write_text(json.dumps(run,indent=2),encoding='utf-8')
if run.get('status')!='PASS':print(json.dumps(run));raise SystemExit(1)
read='''from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import base64,json,shlex,subprocess
nodes=NODES
def collect(node):
 code="""import json
from pathlib import Path
root=Path('/dev/shm/tilexr-addresses-4abdd6b8-v1/tilexr-addresses-59to60-v1')
rows=[]
for p in root.glob('rank*.log'):
 for line in p.read_text(errors='replace').splitlines():
  try:r=json.loads(line)
  except ValueError:continue
  if isinstance(r,dict) and r.get('stage') in ['address_row','receiver_address_row']:rows.append(r)
print(json.dumps(rows))
"""
 wrapper='import base64;exec(base64.b64decode('+repr(base64.b64encode(code.encode()).decode())+'))'
 command=shlex.join(['docker','exec',node['container'],node['python'],'-c',wrapper])
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@'+node['host'],command],capture_output=True,text=True,timeout=25)
 assert p.returncode==0,'Address log read failed';return json.loads(p.stdout)
with ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(collect,nodes))
print(json.dumps([r for group in rows for r in group]))
'''.replace('NODES',repr(nodes))
compile(read,'collect-completed-address-records','exec')
rows=json.loads(run_jump('python3 -',input_data=read.encode(),timeout=45))
sent=[r for r in rows if r['stage']=='address_row'];received=[r for r in rows if r['stage']=='receiver_address_row']
assert len(sent)==len(received)==24
addresses=[]
for peer in [8,12]:
    for row in range(12):
        s=next(r for r in sent if r['peer']==peer and r['row']==row)
        r=next(r for r in received if r['rank']==peer and r['row']==row)
        assert s['bytes']==r['bytes']==5120 and s['token']==(peer+row*16)//6
        assert int(s['source_begin'],16)==int(s['source_base'],16)+s['token']*5120
        assert int(s['mapped_destination_begin'],16)==int(s['mapped_peer_base'],16)+0x250100+row*5120
        assert int(r['local_destination_begin'],16)==int(r['local_peer_base'],16)+0x250100+row*5120
        assert int(s['source_end_exclusive'],16)-int(s['source_begin'],16)==5120
        assert int(r['local_destination_end_exclusive'],16)-int(r['local_destination_begin'],16)==5120
        addresses.append(dict(receiver_global_rank=peer,receiver_local_device=peer%8,row=row,source_token=s['token'],bytes=5120,
            source=s['source_begin'],mapped_destination=s['mapped_destination_begin'],receiver_local=r['local_destination_begin']))
with (output/'addresses.csv').open('w',encoding='utf-8',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=list(addresses[0]));writer.writeheader();writer.writerows(addresses)
record=dict(status='PASS',run_id=run['run_id'],source_revision=revision,original_kernel_revision=preparation['nodes'][0]['base_revision'],
    selected=run['selected'],ranks_verified=run['ranks_verified'],performance_contended=run['performance_contended'],
    cleanup=run['cleanup'],addresses=addresses,peer_bases=[dict(peer=p,
        mapped=next(r['mapped_peer_base'] for r in sent if r['peer']==p),
        receiver_local=next(r['local_peer_base'] for r in received if r['rank']==p)) for p in [8,12]],
    address_scope='New allocation in the same layout; actual KernelArgs, logged before launch outside device timing',
    cases=run['cases'],qualification_skipped_by_user=True)
path=output/'addresses.json';path.write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(path)
print(json.dumps(record))
