"""Measure 100 MTE3+PIPE_ALL copies inside each kernel and average their total duration."""
import base64,csv,hashlib,io,json,subprocess,sys,tarfile,tempfile
from pathlib import Path
folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-loop512-20261216');base.mkdir(exist_ok=True,parents=True)
previous=json.loads((base/'loop512-57to58-v1/run.json').read_text(encoding='utf-8'))
assert previous['status']=='PASS' and len(previous['cleanup'])==2 and all(r['owned_remaining']==0 for r in previous['cleanup'])
revision='7d3f6fa15380bee193fc5b0b2d53c4f33c2c02c5'
build=json.loads((base/'prepare-v1.json').read_text(encoding='utf-8'))
assert build['status']=='PREPARED' and build['revision']==revision
prep=dict(root=build['root'],scan64=base64.b64encode((folder.parent/'ep_transport_direction/scan_available_node.py').read_bytes()).decode(),deploy64=base64.b64encode((folder/'deploy_node.py').read_bytes()).decode())
selection_code=(folder/'select_repeat_jump.py').read_text().replace('__CONFIG__',repr(prep));compile(selection_code,'loop512-select','exec')
selection=json.loads(run_jump('python3 -',input_data=selection_code.encode(),timeout=480))
(base/'selected-pair-v2.json').write_text(json.dumps(selection,indent=2),encoding='utf-8')
if selection['phase']=='WAITING_IDLE_WINDOW_ENDED':print(json.dumps(selection));raise SystemExit(0)
assert selection['phase']=='PREPARED_PAIR' and all(n['deployment']['sha256']==build['sha256'] for n in selection['selected'])
nodes=[{k:n[k] for k in ['host','suffix','port','container','python']} for n in selection['selected']];assert [n['suffix'] for n in nodes]==[57,58]
name='loop512-57to58-v2';output=base/name;output.mkdir(exist_ok=False)
config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,root=build['root'],revision=revision,sha256=build['sha256'],nodes=nodes,master=nodes[0]['host'],control_port=54400,comm_port=54500,domain=37,sender_rank=0,qualification_skipped_by_user=True)
for source,key in [('supervisor.py','supervisor64'),('host_helper.py','helper64')]:
 code=(folder/source).read_text().replace('__CONFIG__',repr(config));compile(code,source,'exec');config[key]=base64.b64encode(code.encode()).decode()
controller=(folder/'controller.py').read_text().replace('__CONFIG__',repr(config));compile(controller,'loop512-controller','exec')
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
 compile(collect,'loop512-archive','exec')
 archives=json.loads(run_jump('python3 -',input_data=collect.encode(),timeout=110));record['archives']=[]
 for r in archives:
  data=base64.b64decode(r['archive']);path=output/('node%d.tgz'%r['node']);path.write_bytes(data)
  record['archives'].append(dict(path=str(path),bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
if record.get('status')=='PASS':
 with (output/'cases.csv').open('w',encoding='utf-8',newline='') as f:
  keys=list(record['cases'][0]);writer=csv.DictWriter(f,fieldnames=keys);writer.writeheader();writer.writerows(record['cases'])
record['evidence_saved']=str(output/'run.json');record['qualification_skipped_by_user']=True
record['repeat_reason']='Prior completed run observed external occupancy; preserve it and remeasure with the same binaries'
record['comparison_run']='loop512-57to58-v1'
(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8');print(json.dumps(record))
if record.get('status')!='PASS' and record.get('phase')!='WAITING_IDLE_WINDOW_ENDED':raise SystemExit(1)
