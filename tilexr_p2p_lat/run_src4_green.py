"""Run local source card four against all eight peer cards on the same host pair."""
import base64,csv,hashlib,json,sys
from pathlib import Path
folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-p2plat-162582-20261216')
build=json.loads((base/'prepare-v2.json').read_text(encoding='utf-8'))
assert build['status']=='PREPARED' and build['revision']=='162582b7a40c9b1b2fe972e07b14c0ecc219754b' and build['npu_started'] is False
prep=dict(root=build['root'],scan64=base64.b64encode((folder.parent/'ep_transport_direction/scan_available_node.py').read_bytes()).decode(),deploy64=base64.b64encode((folder/'deploy_node.py').read_bytes()).decode())
remote=(folder/'select_src4_jump.py').read_text().replace('__CONFIG__',repr(prep));compile(remote,'p2plat-select','exec')
selection=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=480))
(base/'selected-pair-src4-v1.json').write_text(json.dumps(selection,indent=2),encoding='utf-8')
if selection['phase']=='WAITING_IDLE_WINDOW_ENDED':print(json.dumps(selection));raise SystemExit(0)
assert selection['phase']=='PREPARED_PAIR' and all(n['deployment']['sha256']==build['sha256'] for n in selection['selected'])
nodes=[{k:n[k] for k in ['host','suffix','port','container','python']} for n in selection['selected']]
assert [n['suffix'] for n in nodes]==[57,58],'Keep the host pair fixed for the source-card comparison'
name='p2plat-162582-src4-%dto%d-v1'%(nodes[0]['suffix'],nodes[1]['suffix'])
config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,root=build['root'],revision=build['revision'],sha256=build['sha256'],nodes=nodes,master=nodes[0]['host'],comm_port=53700,domain=101,control_port=53850,sender_local=4,
 bench_args=['--suite','p2p_lat','--transport','mem','--direction','both','--p2p-senders','1','--sender-local','4','--ub-buffers','2','--p2p-warmups','5','--p2p-samples','20','--p2p-profile-samples','1'],qualification_skipped_by_user=True)
for source,key in [('supervisor.py','supervisor64'),('host_helper.py','helper64')]:
 code=(folder/source).read_text().replace('__CONFIG__',repr(config));compile(code,source,'exec');config[key]=base64.b64encode(code.encode()).decode()
controller=(folder/'controller.py').read_text().replace('__CONFIG__',repr(config))
controller=controller.replace("and sum(r['traces'] for r in ranks)==16","and sum(r['traces'] for r in ranks)==16 and all(r['traces']==(8 if r['rank'] in [4,12] else 0) for r in ranks)")
compile(controller,'src4-p2plat-controller','exec')
output=base/name;output.mkdir(exist_ok=False)
(output/'config.json').write_text(json.dumps({k:v for k,v in config.items() if not k.endswith('64')},indent=2),encoding='utf-8')
record=json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=1030))
(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
# Release devices first, then retain full logs/JSONL/traces as a green-local archive.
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
 archives=json.loads(run_jump('python3 -',input_data=collect.encode(),timeout=110))
 record['archives']=[]
 for r in archives:
  data=base64.b64decode(r['archive']);path=output/('node%d.tgz'%r['node']);path.write_bytes(data)
  record['archives'].append(dict(path=str(path),bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
if record.get('status')=='PASS':
 compact=[]
 for row in record['cases']:
  compact.append(dict(case=row['case'],direction=row['direction'],target_local_device=row['target_peer']%8,p50_us=row['global_us']['p50'],p95_us=row['global_us']['p95'],event_p50_us=row['event_max_us']['p50'],profile_p50_us=row['profile_global_us']['p50'],profile_overhead_ratio=row['profile_overhead_ratio'],gbps=row['gbps_per_rank']['p50']))
 with (output/'cases.csv').open('w',encoding='utf-8',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=list(compact[0]));writer.writeheader();writer.writerows(compact)
 record['cases']=compact
record['evidence_saved']=str(output/'run.json');record['qualification_skipped_by_user']=True
record['source_local_device']=4;record['active_sender_global_ranks']={'a2b':4,'b2a':12};record['target_local_devices']=list(range(8))
(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
print(json.dumps(record))
if record.get('status')!='PASS' and record.get('phase')!='WAITING_IDLE_WINDOW_ENDED':raise SystemExit(1)
