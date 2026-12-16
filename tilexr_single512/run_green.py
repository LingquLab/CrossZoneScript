"""Compare one aligned 512-byte MEM write from source card zero to peer cards zero and four."""
import base64,csv,hashlib,io,json,subprocess,sys,tarfile,tempfile
from pathlib import Path
folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-single512-20261216');base.mkdir(exist_ok=True,parents=True)
previous_base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-p2plat-162582-20261216')
previous=json.loads((previous_base/'p2plat-162582-src4-57to58-v1/run.json').read_text(encoding='utf-8'))
assert previous['status']=='PASS' and len(previous['cleanup'])==2 and all(r['owned_remaining']==0 for r in previous['cleanup'])
original=json.loads(Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216/prepare-v1.json').read_text(encoding='utf-8'))['build']
revision='8997efa9c0b163b54bdc97f8bc945b0a594a3cc5'
git=['git','-c','core.autocrlf=false','-c','core.eol=lf'];clone=Path(tempfile.mkdtemp(prefix='tilexr-single512-'))
for argv in [git+['clone','--depth','1','--branch','feat/independent-mem-peer-probe-4abdd6b8','https://github.com/LingquLab/TileXR.git',str(clone)],git+['-C',str(clone),'fetch','--depth','1','origin',revision],git+['-C',str(clone),'checkout','--detach',revision]]:
 p=subprocess.run(argv,capture_output=True,timeout=120);assert p.returncode==0,'Pinned single-packet source preparation failed'
assert subprocess.check_output(git+['-C',str(clone),'rev-parse','HEAD'],text=True).strip()==revision
blob=io.BytesIO()
with tarfile.open(fileobj=blob,mode='w:gz',dereference=True) as archive:
 for name in ['include','src/cmake','src/common','tests/memory/peer_send']:archive.add(clone/name,arcname=name)
payload=json.dumps(dict(revision=revision,archive=base64.b64encode(blob.getvalue()).decode(),base_sha256=original['sha256']))
remote='''import base64,json,shlex,subprocess
from pathlib import Path
stage=Path('/dev/shm/tilexr-single512-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
code='import base64;exec(base64.b64decode('+repr(BUILD64)+'))'
command=shlex.join(['docker','exec','-i','deepep_test','/usr/local/python3.12.13/bin/python3','-c',code])
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',command],input=PAYLOAD,capture_output=True,text=True,timeout=180)
(stage/'build.stdout.log').write_text(p.stdout);(stage/'build.stderr.log').write_text(p.stderr)
try:r=json.loads(p.stdout)
except ValueError:r=dict(status='MISSING_RECEIPT',remote_exit=p.returncode,stderr_tail=p.stderr[-250:])
(stage/'result.json').write_text(json.dumps(r,indent=2));print(json.dumps(r))
'''.replace('BUILD64',repr(base64.b64encode((folder/'build_node.py').read_bytes()).decode())).replace('PAYLOAD',repr(payload))
compile(remote,'single512-build','exec')
build=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=210))
(base/'prepare-v1.json').write_text(json.dumps(build,indent=2),encoding='utf-8')
if build.get('status')!='PREPARED':print(json.dumps(build));raise SystemExit(1)
prep=dict(root=build['root'],scan64=base64.b64encode((folder.parent/'ep_transport_direction/scan_available_node.py').read_bytes()).decode(),deploy64=base64.b64encode((folder/'deploy_node.py').read_bytes()).decode())
selection_code=(folder/'select_jump.py').read_text().replace('__CONFIG__',repr(prep));compile(selection_code,'single512-select','exec')
selection=json.loads(run_jump('python3 -',input_data=selection_code.encode(),timeout=480))
(base/'selected-pair-v1.json').write_text(json.dumps(selection,indent=2),encoding='utf-8')
if selection['phase']=='WAITING_IDLE_WINDOW_ENDED':print(json.dumps(selection));raise SystemExit(0)
assert selection['phase']=='PREPARED_PAIR' and all(n['deployment']['sha256']==build['sha256'] for n in selection['selected'])
nodes=[{k:n[k] for k in ['host','suffix','port','container','python']} for n in selection['selected']];assert [n['suffix'] for n in nodes]==[57,58]
name='single512-57to58-v1';output=base/name;output.mkdir(exist_ok=False)
config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,root=build['root'],revision=revision,sha256=build['sha256'],nodes=nodes,master=nodes[0]['host'],control_port=54000,comm_port=54100,domain=37,sender_rank=0,qualification_skipped_by_user=True)
for source,key in [('supervisor.py','supervisor64'),('host_helper.py','helper64')]:
 code=(folder/source).read_text().replace('__CONFIG__',repr(config));compile(code,source,'exec');config[key]=base64.b64encode(code.encode()).decode()
controller=(folder/'controller.py').read_text().replace('__CONFIG__',repr(config));compile(controller,'single512-controller','exec')
(output/'config.json').write_text(json.dumps({k:v for k,v in config.items() if not k.endswith('64')},indent=2),encoding='utf-8')
record=json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=1030))
(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
if record.get('npu_started') and len(record.get('cleanup',[]))==2 and all(r['owned_remaining']==0 for r in record['cleanup']):
 collect='''import base64,json,shlex,subprocess
nodes=NODES
result=[]
for i,node in enumerate(nodes):
 command=shlex.join(['docker','exec',node['container'],'tar','-czf','-','-C',ROOT,NAME])
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@'+node['host'],command],capture_output=True,timeout=45)
 assert p.returncode==0 and len(p.stdout)<16*1024*1024
 result.append(dict(node=i,archive=base64.b64encode(p.stdout).decode()))
print(json.dumps(result))
'''.replace('NODES',repr(nodes)).replace('ROOT',repr(config['root'])).replace('NAME',repr(name))
 compile(collect,'single512-archive','exec')
 archives=json.loads(run_jump('python3 -',input_data=collect.encode(),timeout=110));record['archives']=[]
 for r in archives:
  data=base64.b64decode(r['archive']);path=output/('node%d.tgz'%r['node']);path.write_bytes(data)
  record['archives'].append(dict(path=str(path),bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
if record.get('status')=='PASS':
 with (output/'cases.csv').open('w',encoding='utf-8',newline='') as f:
  keys=list(record['cases'][0]);writer=csv.DictWriter(f,fieldnames=keys);writer.writeheader();writer.writerows(record['cases'])
record['evidence_saved']=str(output/'run.json');record['qualification_skipped_by_user']=True
(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8');print(json.dumps(record))
if record.get('status')!='PASS' and record.get('phase')!='WAITING_IDLE_WINDOW_ENDED':raise SystemExit(1)
