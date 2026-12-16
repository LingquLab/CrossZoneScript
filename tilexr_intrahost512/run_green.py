"""Measure local-card and same-host peer copies using the already-tested device kernel."""
import base64,csv,hashlib,json,subprocess,sys,tempfile
from pathlib import Path
folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-intrahost512-20261216');base.mkdir(exist_ok=True,parents=True)
priorbase=Path('D:/project/moegaMoePod/benchMark测试/tilexr-mte3-pods-20261216')
prior=json.loads((priorbase/'batch-result-v1.json').read_text(encoding='utf-8'))
assert prior['status']=='PASS' and all(len(r['cleanup'])==2 and all(c['owned_remaining']==0 for c in r['cleanup']) for r in prior['cases'])
old=json.loads((priorbase/'prepare-v1.json').read_text(encoding='utf-8'));assert old['status']=='PREPARED'
inventory=json.loads((priorbase/'inventory-v1.json').read_text(encoding='utf-8'))
host=next(r for r in inventory['hosts'] if r['suffix']==54)
env=next(e for e in host['environments'] if e['container']=='megamoe_hzy_p257' and e['sdk']=='/usr/local/Ascend/cann-9.3.0.P257')
node=dict(host=host['host'],suffix=54,port=22,container=env['container'],python=env['python'],image_id=env['image_id'])
revision='8dd89c632c619acebfa1fe537f0931e01e524f83'
git=['git','-c','core.autocrlf=false','-c','core.eol=lf'];clone=Path(tempfile.mkdtemp(prefix='tilexr-intrahost512-'))
for argv in [git+['clone','--depth','1','--branch','feat/independent-mem-peer-probe-4abdd6b8','https://github.com/LingquLab/TileXR.git',str(clone)],git+['-C',str(clone),'fetch','--depth','1','origin',revision],git+['-C',str(clone),'checkout','--detach',revision]]:
 p=subprocess.run(argv,capture_output=True,timeout=120);assert p.returncode==0,'Pinned single-host source preparation failed'
files={n:(clone/'tests/memory/peer_send'/n).read_text(encoding='utf-8') for n in ['host.cpp','contract.h']}
payload=json.dumps(dict(revision=revision,files=files,base_sha256=old['sha256']))
remote='''from pathlib import Path
import json,shlex,subprocess,time
node=NODE
stage=Path('/dev/shm/tilexr-intrahost512-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
prior=json.loads(Path('/dev/shm/tilexr-native-controller-mte3-crosspod1to2-54to66-v1/result.json').read_text())
assert prior['status']=='PASS' and all(r['owned_remaining']==0 for r in prior['cleanup'])
remaining=max(r.get('ended',0) for r in prior['states'])+60-time.time()
if remaining>0:time.sleep(min(60,remaining))
code='import base64;exec(base64.b64decode('+repr(BUILD64)+'))'
command=shlex.join(['docker','exec','-i',node['container'],node['python'],'-c',code])
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@'+node['host'],command],input=PAYLOAD,capture_output=True,text=True,timeout=110)
(stage/'build.stdout.log').write_text(p.stdout);(stage/'build.stderr.log').write_text(p.stderr)
try:r=json.loads(p.stdout)
except ValueError:r=dict(status='MISSING_RECEIPT',remote_exit=p.returncode,error=p.stderr[-200:])
(stage/'result.json').write_text(json.dumps(r,indent=2));print(json.dumps(r))
'''.replace('NODE',repr(node)).replace('BUILD64',repr(base64.b64encode((folder/'build_node.py').read_bytes()).decode())).replace('PAYLOAD',repr(payload))
compile(remote,'intrahost-build','exec')
build=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=195))
(base/'prepare-v1.json').write_text(json.dumps(build,indent=2),encoding='utf-8')
if build.get('status')!='PREPARED':print(json.dumps(build));raise SystemExit(1)
assert all(build['sha256'][name]==digest for name,digest in old['sha256'].items() if name!='bin/tilexr_peer_send_host')
name='mte3-intrahost54-v1';output=base/name;output.mkdir(exist_ok=False)
config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,root=build['root'],revision=revision,sha256=build['sha256'],nodes=[node],master=node['host'],control_port=55600,comm_port=55700,domain=37,sender_rank=0,qualification_skipped_by_user=True)
for source,key in [('supervisor.py','supervisor64'),('host_helper.py','helper64')]:
 code=(folder/source).read_text().replace('__CONFIG__',repr(config));compile(code,source,'exec');config[key]=base64.b64encode(code.encode()).decode()
controller=(folder/'controller.py').read_text().replace('__CONFIG__',repr(config));compile(controller,'intrahost-controller','exec')
(output/'config.json').write_text(json.dumps({k:v for k,v in config.items() if not k.endswith('64')},indent=2),encoding='utf-8')
record=json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=1030))
record['topology']='single_host';record['kernel_revision']=old['revision'];record['device_artifacts_unchanged']=True
(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
if record.get('npu_started') and len(record.get('cleanup',[]))==1 and all(c['owned_remaining']==0 for c in record['cleanup']):
 collect='''import base64,json,shlex,subprocess
node=NODE
command=shlex.join(['docker','exec',node['container'],'tar','-czf','-','-C',ROOT,NAME])
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@'+node['host'],command],capture_output=True,timeout=45)
assert p.returncode==0 and len(p.stdout)<16*1024*1024
print(json.dumps(dict(archive=base64.b64encode(p.stdout).decode())))
'''.replace('NODE',repr(node)).replace('ROOT',repr(config['root'])).replace('NAME',repr(name))
 compile(collect,'intrahost-archive','exec')
 archive=json.loads(run_jump('python3 -',input_data=collect.encode(),timeout=70))
 data=base64.b64decode(archive['archive']);path=output/'node0.tgz';path.write_bytes(data)
 record['archive']=dict(path=str(path),bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
if record.get('status')=='PASS':
 with (output/'cases.csv').open('w',encoding='utf-8',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=list(record['cases'][0]));writer.writeheader();writer.writerows(record['cases'])
record['evidence_saved']=str(output/'run.json');record['qualification_skipped_by_user']=True
(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8');print(json.dumps(record))
if record.get('status')!='PASS' and record.get('phase')!='WAITING_IDLE_WINDOW_ENDED':raise SystemExit(1)
