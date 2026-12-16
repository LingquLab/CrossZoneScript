"""Compare same-pod and cross-pod MTE3-only loop fences with one final PIPE_ALL."""
import base64,csv,hashlib,io,json,subprocess,sys,tarfile,tempfile,time
from pathlib import Path
folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-mte3-pods-20261216')
inventory=json.loads((base/'inventory-v1.json').read_text(encoding='utf-8'))
nodes=[]
for suffix in [54,55,66]:
 row=next(r for r in inventory['hosts'] if r['suffix']==suffix)
 env=next(e for e in row['environments'] if e['container']=='megamoe_hzy_p257' and e['sdk']=='/usr/local/Ascend/cann-9.3.0.P257' and e['device_nodes']==list(range(8)))
 nodes.append(dict(host=row['host'],suffix=suffix,port=row['port'],container=env['container'],python=env['python'],pod=row['pod'],image_id=env['image_id']))
assert nodes[0]['pod']==nodes[1]['pod'] and nodes[0]['pod']!=nodes[2]['pod']
assert len({n['image_id'] for n in nodes})==1
prior=json.loads(Path('D:/project/moegaMoePod/benchMark测试/tilexr-rtt512-20261216/rtt512-57to58-v1/run.json').read_text(encoding='utf-8'))
assert prior['status']=='PASS' and len(prior['cleanup'])==2 and all(r['owned_remaining']==0 for r in prior['cleanup'])
original=json.loads(Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216/prepare-v1.json').read_text(encoding='utf-8'))['build']
revision='b0b1a75ea499ae5675e7249bd5e55a23803a5ad0'
git=['git','-c','core.autocrlf=false','-c','core.eol=lf'];clone=Path(tempfile.mkdtemp(prefix='tilexr-mte3-pods-'))
for argv in [git+['clone','--depth','1','--branch','feat/independent-mem-peer-probe-4abdd6b8','https://github.com/LingquLab/TileXR.git',str(clone)],git+['-C',str(clone),'fetch','--depth','1','origin',revision],git+['-C',str(clone),'checkout','--detach',revision]]:
 p=subprocess.run(argv,capture_output=True,timeout=120);assert p.returncode==0,'Pinned MTE3-loop source fetch failed'
assert subprocess.check_output(git+['-C',str(clone),'rev-parse','HEAD'],text=True).strip()==revision
blob=io.BytesIO()
with tarfile.open(fileobj=blob,mode='w:gz',dereference=True) as archive:
 for name in ['include','src/cmake','src/common','tests/memory/peer_send']:archive.add(clone/name,arcname=name)
payload=json.dumps(dict(revision=revision,archive=base64.b64encode(blob.getvalue()).decode(),base_sha256=original['sha256']))
remote='''import base64,json,shlex,subprocess
from pathlib import Path
stage=Path('/dev/shm/tilexr-mte3-pods-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
code='import base64;exec(base64.b64decode('+repr(BUILD64)+'))'
command=shlex.join(['docker','exec','-i','deepep_test','/usr/local/python3.12.13/bin/python3','-c',code])
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',command],input=PAYLOAD,capture_output=True,text=True,timeout=180)
(stage/'build.stdout.log').write_text(p.stdout);(stage/'build.stderr.log').write_text(p.stderr)
try:r=json.loads(p.stdout)
except ValueError:r=dict(status='MISSING_RECEIPT',remote_exit=p.returncode,error=p.stderr[-200:])
(stage/'result.json').write_text(json.dumps(r,indent=2));print(json.dumps(r))
'''.replace('BUILD64',repr(base64.b64encode((folder/'build_node.py').read_bytes()).decode())).replace('PAYLOAD',repr(payload))
compile(remote,'mte3-pods-build','exec')
build=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=210))
(base/'prepare-v1.json').write_text(json.dumps(build,indent=2),encoding='utf-8')
if build.get('status')!='PREPARED':print(json.dumps(build));raise SystemExit(1)
prep=dict(root=build['root'],nodes=nodes,deploy64=base64.b64encode((folder/'deploy_node.py').read_bytes()).decode())
code=(folder/'deploy_jump.py').read_text().replace('__CONFIG__',repr(prep));compile(code,'mte3-pods-deploy','exec')
deployment=json.loads(run_jump('python3 -',input_data=code.encode(),timeout=180))
(base/'deploy-v1.json').write_text(json.dumps(deployment,indent=2),encoding='utf-8')
if not deployment['all_prepared']:print(json.dumps(deployment));raise SystemExit(1)
assert all(n['record']['sha256']==build['sha256'] for n in deployment['nodes'])
records=[];matrix=[('samepod1-54to55',[nodes[0],nodes[1]]),('crosspod1to2-54to66',[nodes[0],nodes[2]])]
for index,(label,pair) in enumerate(matrix):
 if index and records[-1].get('npu_started'):time.sleep(60)
 name='mte3-'+label+'-v1';output=base/name;output.mkdir(exist_ok=False)
 config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,root=build['root'],revision=revision,sha256=build['sha256'],nodes=pair,master=pair[0]['host'],control_port=55000+index*200,comm_port=55100+index*200,domain=37,sender_rank=0,qualification_skipped_by_user=True)
 for source,key in [('supervisor.py','supervisor64'),('host_helper.py','helper64')]:
  code=(folder/source).read_text().replace('__CONFIG__',repr(config));compile(code,source,'exec');config[key]=base64.b64encode(code.encode()).decode()
 controller=(folder/'controller.py').read_text().replace('__CONFIG__',repr(config));compile(controller,'mte3-pod-controller','exec')
 (output/'config.json').write_text(json.dumps({k:v for k,v in config.items() if not k.endswith('64')},indent=2),encoding='utf-8')
 record=json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=1030))
 record['topology']='same_pod' if index==0 else 'cross_pod';record['source_pod']=pair[0]['pod'];record['target_pod']=pair[1]['pod']
 (output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
 if record.get('npu_started') and len(record.get('cleanup',[]))==2 and all(r['owned_remaining']==0 for r in record['cleanup']):
  collect='''import base64,json,shlex,subprocess
nodes=NODES
rows=[]
for i,node in enumerate(nodes):
 command=shlex.join(['docker','exec',node['container'],'tar','-czf','-','-C',ROOT,NAME])
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-p',str(node['port']),'root@'+node['host'],command],capture_output=True,timeout=45)
 assert p.returncode==0 and len(p.stdout)<16*1024*1024
 rows.append(dict(node=i,archive=base64.b64encode(p.stdout).decode()))
print(json.dumps(rows))
'''.replace('NODES',repr(pair)).replace('ROOT',repr(config['root'])).replace('NAME',repr(name))
  compile(collect,'mte3-pods-archive','exec')
  archives=json.loads(run_jump('python3 -',input_data=collect.encode(),timeout=110));record['archives']=[]
  for row in archives:
   data=base64.b64decode(row['archive']);path=output/('node%d.tgz'%row['node']);path.write_bytes(data)
   record['archives'].append(dict(path=str(path),bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
 if record.get('status')=='PASS':
  with (output/'cases.csv').open('w',encoding='utf-8',newline='') as f:
   writer=csv.DictWriter(f,fieldnames=list(record['cases'][0]));writer.writeheader();writer.writerows(record['cases'])
 record['evidence_saved']=str(output/'run.json');(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
 records.append(record);(base/'batch-state-v1.json').write_text(json.dumps(dict(phase='RUNNING' if index==0 else 'FINISHED',cases=records),indent=2),encoding='utf-8')
 if record.get('npu_started') and record.get('status')!='PASS':break
result=dict(status='PASS' if len(records)==2 and all(r.get('status')=='PASS' for r in records) else 'NOT_PASS',revision=revision,cases=records)
(base/'batch-result-v1.json').write_text(json.dumps(result,indent=2),encoding='utf-8');result['evidence_saved']=str(base/'batch-result-v1.json');print(json.dumps(result))
if result['status']!='PASS':raise SystemExit(1)
