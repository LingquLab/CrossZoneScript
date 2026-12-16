"""在所选两机复用既有二进制，测循环内 MTE3 屏障、循环后 ALL 屏障。"""
import base64,csv,hashlib,json,sys
from pathlib import Path
folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
ATTEMPT = 1
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-mte3-pods-20261216')
build=json.loads((base/'prepare-v1.json').read_text(encoding='utf-8'))
assert build['status']=='PREPARED' and build['revision']=='b0b1a75ea499ae5675e7249bd5e55a23803a5ad0'
prior=json.loads((base/'batch-result-v1.json').read_text(encoding='utf-8'))
assert prior['status']=='PASS' and all(len(r['cleanup'])==2 and all(c['owned_remaining']==0 for c in r['cleanup']) for r in prior['cases'])
inventory=json.loads((base/'inventory-v1.json').read_text(encoding='utf-8'))
nodes=[]
for suffix in [65,66]:
 host=next(r for r in inventory['hosts'] if r['suffix']==suffix)
 env=next(e for e in host['environments'] if e['container']=='megamoe_hzy_p257' and e['sdk']==build['sdk'] and e['device_nodes']==list(range(8)))
 nodes.append(dict(host=host['host'],suffix=suffix,port=22,container=env['container'],python=env['python'],image_id=env['image_id']))
prep=dict(root=build['root'],nodes=nodes,deploy64=base64.b64encode((folder/'deploy_node.py').read_bytes()).decode(),deploy_name='tilexr-mte3-pod2pair-deploy-4abdd6b8-v%d'%ATTEMPT)
code=(folder/'deploy_pod2pair_jump.py').read_text().replace('__CONFIG__',repr(prep));compile(code,'pod2pair-deploy','exec')
deployment=json.loads(run_jump('python3 -',input_data=code.encode(),timeout=180))
(base/('deploy-pod2pair-v%d.json'%ATTEMPT)).write_text(json.dumps(deployment,indent=2),encoding='utf-8')
if not deployment['all_prepared']:print(json.dumps(deployment));raise SystemExit(1)
assert all(n['record']['sha256']==build['sha256'] for n in deployment['nodes'])
name='mte3-pod2pair-65to66-v%d'%ATTEMPT;output=base/name;output.mkdir(exist_ok=False)
config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,root=build['root'],revision=build['revision'],sha256=build['sha256'],nodes=nodes,master=nodes[0]['host'],control_port=56400,comm_port=56500,domain=37,sender_rank=0,qualification_skipped_by_user=True)
for source,key in [('supervisor.py','supervisor64'),('host_helper.py','helper64')]:
 code=(folder/source).read_text().replace('__CONFIG__',repr(config));compile(code,source,'exec');config[key]=base64.b64encode(code.encode()).decode()
controller=(folder/'controller.py').read_text().replace('__CONFIG__',repr(config)).replace('deadline=time.monotonic()+300','deadline=time.monotonic()+600')
compile(controller,'pod2pair-controller','exec')
(output/'config.json').write_text(json.dumps({k:v for k,v in config.items() if not k.endswith('64')},indent=2),encoding='utf-8')
record=json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=1350))
record.update(topology='same_pod',source_pod='pod2',target_pod='pod2',original_host_pair=False,binaries_reused=True)
(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
if record.get('npu_started') and len(record.get('cleanup',[]))==2 and all(c['owned_remaining']==0 for c in record['cleanup']):
 collect='''import base64,json,shlex,subprocess
nodes=NODES
rows=[]
for i,node in enumerate(nodes):
 command=shlex.join(['docker','exec',node['container'],'tar','-czf','-','-C',ROOT,NAME])
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@'+node['host'],command],capture_output=True,timeout=45)
 assert p.returncode==0 and len(p.stdout)<16*1024*1024
 rows.append(dict(node=i,archive=base64.b64encode(p.stdout).decode()))
print(json.dumps(rows))
'''.replace('NODES',repr(nodes)).replace('ROOT',repr(config['root'])).replace('NAME',repr(name))
 compile(collect,'pod2pair-archive','exec')
 archives=json.loads(run_jump('python3 -',input_data=collect.encode(),timeout=110));record['archives']=[]
 for r in archives:
  data=base64.b64decode(r['archive']);path=output/('node%d.tgz'%r['node']);path.write_bytes(data)
  record['archives'].append(dict(path=str(path),bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
if record.get('status')=='PASS':
 with (output/'cases.csv').open('w',encoding='utf-8',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=list(record['cases'][0]));writer.writeheader();writer.writerows(record['cases'])
record['evidence_saved']=str(output/'run.json');(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8');print(json.dumps(record))
if record.get('status')!='PASS' and record.get('phase')!='WAITING_IDLE_WINDOW_ENDED':raise SystemExit(1)
