"""After the new-code run closes, test the old independent kernel with aligned destination addresses."""
import base64,csv,json,subprocess,sys,tempfile
from pathlib import Path
folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-p2plat-162582-20261216')
new_run=json.loads((base/'p2plat-162582-57to58-v1/run.json').read_text(encoding='utf-8'))
assert new_run['status']=='PASS' and len(new_run['cleanup'])==2 and all(r['owned_remaining']==0 for r in new_run['cleanup'])
oldbase=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
original=json.loads((oldbase/'prepare-v1.json').read_text(encoding='utf-8'))['build']
assert original['status']=='PREPARED' and original['revision']=='f97c02867c450c66318ab9046a62079ff6f4c113'
revision='0bee110517c4fac891f1cff179c49ee959e0a034'
git=['git','-c','core.autocrlf=false','-c','core.eol=lf']
clone=Path(tempfile.mkdtemp(prefix='tilexr-align512-'))
for argv in [git+['clone','--depth','1','--branch','feat/independent-mem-peer-probe-4abdd6b8','https://github.com/LingquLab/TileXR.git',str(clone)],git+['-C',str(clone),'fetch','--depth','1','origin',revision],git+['-C',str(clone),'checkout','--detach',revision]]:
 p=subprocess.run(argv,capture_output=True,timeout=120);assert p.returncode==0,'Pinned alignment source fetch failed'
files={n:(clone/'tests/memory/peer_send'/n).read_text(encoding='utf-8') for n in ['host.cpp','contract.h']}
payload=json.dumps(dict(revision=revision,files=files,base_sha256=original['sha256']))
node64=base64.b64encode((folder/'prepare_align512_node.py').read_bytes()).decode()
scan64=base64.b64encode((folder.parent/'ep_transport_direction/scan_available_node.py').read_bytes()).decode()
remote='''from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json,shlex,subprocess,time
stage=Path('/dev/shm/tilexr-align512-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
payload=PAYLOAD
node64=NODE64
scan64=SCAN64
def ssh(suffix,command,**kwargs):
 return subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),command],**kwargs)
# The preceding user-requested new-code measurement must have released both hosts.
prior=json.loads(Path('/dev/shm/tilexr-native-controller-p2plat-162582-57to58-v1/result.json').read_text())
assert prior['status']=='PASS' and all(x['owned_remaining']==0 for x in prior['cleanup'])
def prepare(suffix):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 command=shlex.join(['docker','exec','-i','deepep_test','/usr/local/python3.12.13/bin/python3','-c',code])
 p=ssh(suffix,command,input=payload,capture_output=True,text=True,timeout=110)
 (stage/('node-%d.stdout.log'%suffix)).write_text(p.stdout);(stage/('node-%d.stderr.log'%suffix)).write_text(p.stderr)
 try:r=json.loads(p.stdout)
 except ValueError:r=dict(status='MISSING_RECEIPT',remote_exit=p.returncode)
 r['host']='7.248.102.'+str(suffix);return r
with ThreadPoolExecutor(max_workers=4) as pool:prepared=list(pool.map(prepare,range(57,61)))
result=dict(npu_started=False,nodes=prepared,all_prepared=all(r.get('status')=='PREPARED' for r in prepared))
(stage/'prepare.json').write_text(json.dumps(result,indent=2))
if not result['all_prepared']:print(json.dumps(result));raise SystemExit(0)
assert all(r['sha256']==prepared[0]['sha256'] for r in prepared)
last_end=max(s.get('ended',0) for s in prior['states']);remaining=last_end+60-time.time()
if remaining>0:time.sleep(min(remaining,60))
def inspect(suffix):
 code='import base64;exec(base64.b64decode('+repr(scan64)+'))'
 p=ssh(suffix,'python3 -c '+shlex.quote(code)+' '+str(suffix),capture_output=True,text=True,timeout=80)
 if p.returncode:return dict(host='7.248.102.'+str(suffix),occupancy='unknown')
 r=json.loads(p.stdout);r['suffix']=suffix;return r
selected=[];deadline=time.monotonic()+240
while time.monotonic()<deadline:
 with ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(inspect,range(57,61)))
 ready=[r for r in rows if r.get('occupancy')=='idle' and any(e.get('container')=='deepep_test' and e.get('probe_exit')==0 for e in r.get('test_containers',[]))]
 result['hosts']=[dict(host=r['host'],occupancy=r['occupancy']) for r in rows]
 if len(ready)>=2:
  selected=[dict(host=r['host'],suffix=r['suffix'],port=22,container='deepep_test',python='/usr/local/python3.12.13/bin/python3') for r in ready[:2]];break
 (stage/'status.json').write_text(json.dumps(result));time.sleep(5)
result.update(phase='PREPARED_PAIR' if selected else 'WAITING_IDLE_WINDOW_ENDED',selected=selected)
(stage/'result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
'''.replace('PAYLOAD',repr(payload)).replace('NODE64',repr(node64)).replace('SCAN64',repr(scan64))
compile(remote,'prepare-aligned-hosts','exec')
preparation=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=490))
(base/'align512-prepared-v1.json').write_text(json.dumps(preparation,indent=2),encoding='utf-8')
if not preparation['all_prepared']:print(json.dumps(preparation));raise SystemExit(1)
if preparation['phase']=='WAITING_IDLE_WINDOW_ENDED':print(json.dumps(preparation));raise SystemExit(0)
nodes=preparation['selected'];name='tilexr-align512-%dto%d-v1'%(nodes[0]['suffix'],nodes[1]['suffix'])
config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,root='/dev/shm/tilexr-align512-4abdd6b8-v1',revision=revision,sha256=preparation['nodes'][0]['sha256'],nodes=nodes,master=nodes[0]['host'],control_port=53400,comm_port=53500,domain=37,sender_rank=0,qualification_skipped_by_user=True)
old=folder.parent/'tilexr_mem_independent'
for file,key in [('native_supervisor.py','supervisor64'),('native_host_helper.py','helper64')]:
 code=(old/file).read_text().replace('__CONFIG__',repr(config));compile(code,file,'exec');config[key]=base64.b64encode(code.encode()).decode()
controller=(old/'native_controller.py').read_text().replace('__CONFIG__',repr(config)).replace('deadline=time.monotonic()+900','deadline=time.monotonic()+300')
compile(controller,'align512-controller','exec')
output=base/name;output.mkdir(exist_ok=False)
(output/'config.json').write_text(json.dumps({k:v for k,v in config.items() if not k.endswith('64')},indent=2),encoding='utf-8')
run=json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=1030))
(output/'run.json').write_text(json.dumps(run,indent=2),encoding='utf-8')
if run.get('status')!='PASS':print(json.dumps(run));raise SystemExit(1)
collect='''from concurrent.futures import ThreadPoolExecutor
import base64,json,shlex,subprocess
nodes=__NODES__
run_root=__RUN_ROOT__
run_name=__RUN_NAME__
def read(node):
 code="""import json
from pathlib import Path
root=Path(LOCAL_ROOT_TOKEN)/LOCAL_NAME_TOKEN
rows=[]
for p in root.glob('rank*.log'):
 for line in p.read_text(errors='replace').splitlines():
  try:r=json.loads(line)
  except ValueError:continue
  if isinstance(r,dict) and r.get('stage') in ['address_row','receiver_address_row']:rows.append(r)
print(json.dumps(rows))
""".replace('LOCAL_ROOT_TOKEN',repr(run_root)).replace('LOCAL_NAME_TOKEN',repr(run_name))
 command=shlex.join(['docker','exec',node['container'],node['python'],'-c','import base64;exec(base64.b64decode('+repr(base64.b64encode(code.encode()).decode())+'))'])
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@'+node['host'],command],capture_output=True,text=True,timeout=30)
 assert p.returncode==0;return json.loads(p.stdout)
with ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,nodes))
print(json.dumps([r for group in rows for r in group]))
'''.replace('__NODES__',repr(nodes)).replace('__RUN_ROOT__',repr(config['root'])).replace('__RUN_NAME__',repr(name))
compile(collect,'align512-address-collect','exec')
rows=json.loads(run_jump('python3 -',input_data=collect.encode(),timeout=50))
(output/'address-rows.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
sent=[r for r in rows if r['stage']=='address_row'];received=[r for r in rows if r['stage']=='receiver_address_row']
assert len(sent)==len(received)==96
addresses=[]
for peer in range(8,16):
 for row in range(12):
  a=next(r for r in sent if r['peer']==peer and r['row']==row);b=next(r for r in received if r['rank']==peer and r['row']==row)
  mapped=int(a['mapped_destination_begin'],16);local=int(b['local_destination_begin'],16)
  assert mapped%512==local%512==0 and a['bytes']==b['bytes']==5120
  assert mapped-int(a['mapped_peer_base'],16)==0x250200+row*5120
  assert local-int(b['local_peer_base'],16)==0x250200+row*5120
  assert int(a['source_begin'],16)-int(a['source_base'],16)==a['token']*5120
  addresses.append(dict(peer=peer,target_local_device=peer%8,row=row,source=a['source_begin'],mapped_destination=a['mapped_destination_begin'],receiver_local=b['local_destination_begin']))
with (output/'addresses.csv').open('w',encoding='utf-8',newline='') as f:
 writer=csv.DictWriter(f,fieldnames=list(addresses[0]));writer.writeheader();writer.writerows(addresses)
record=dict(status='PASS',source_revision=revision,kernel_runtime_revision=original['revision'],kernel_runtime_unchanged=True,source_guard_bytes=256,destination_alignment_bytes=512,destination_first_row_offset='0x250200',address_rows_verified=96,
 selected=run['selected'],ranks_verified=run['ranks_verified'],performance_contended=run['performance_contended'],cleanup=run['cleanup'],cases=run['cases'],
 peer_addresses=[dict(peer=p,mapped_destination=next(a['mapped_destination'] for a in addresses if a['peer']==p),receiver_local=next(a['receiver_local'] for a in addresses if a['peer']==p),modulo_512=0) for p in range(8,16)])
path=output/'verified-result.json';path.write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(path);print(json.dumps(record))
