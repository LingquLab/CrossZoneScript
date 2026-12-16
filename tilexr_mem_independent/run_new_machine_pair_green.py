"""Replace both original hosts and directly repeat the pure TileXR single-sender MEM sweep."""
import base64
import csv
import json
from pathlib import Path
import sys

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
previous=json.loads((base/'alternate-senders-v1.json').read_text(encoding='utf-8'))
assert previous['phase']=='FINISHED' and previous['status']=='PASS'
assert all(len(r['cleanup'])==2 and all(c['owned_remaining']==0 for c in r['cleanup']) for r in previous['cases'])
build=json.loads((base/'prepare-v1.json').read_text(encoding='utf-8'))['build']
assert build['status']=='PREPARED' and build['revision']=='f97c02867c450c66318ab9046a62079ff6f4c113'
scan64=base64.b64encode((folder.parent/'ep_transport_direction/scan_available_node.py').read_bytes()).decode()
deploy64=base64.b64encode((folder/'deploy_node.py').read_bytes()).decode()
remote='''from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime,timezone
import base64,itertools,json,shlex,subprocess,time
scan64=SCAN64
deploy64=DEPLOY64
stage=Path('/dev/shm/tilexr-new-machines-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
def ssh(suffix,command,**kwargs):
 return subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-o','ConnectionAttempts=1',
  'root@7.248.102.'+str(suffix),command],**kwargs)
def read(suffix):
 code='import base64;exec(base64.b64decode('+repr(scan64)+'))'
 p=ssh(suffix,'python3 -c '+shlex.quote(code)+' '+str(suffix),capture_output=True,text=True,timeout=100)
 if p.returncode:return dict(suffix=suffix,host='7.248.102.'+str(suffix),read_exit=p.returncode)
 row=json.loads(p.stdout);row['suffix']=suffix;return row
selected=[];deadline=time.monotonic()+300
while time.monotonic()<deadline:
 with ThreadPoolExecutor(max_workers=6) as pool:rows=list(pool.map(read,range(59,65)))
 ready=[]
 for row in rows:
  if row.get('occupancy')!='idle':continue
  envs=[c for c in row.get('test_containers',[]) if c['container']=='deepep_test' and c.get('probe_exit')==0 and
   c.get('sdk')=='/usr/local/Ascend/cann-9.3.0.P257' and c.get('device_nodes')==list(range(8))]
  if envs:
   c=envs[0];ready.append(dict(host=row['host'],suffix=row['suffix'],port=22,container=c['container'],python=c['executable']))
 if len(ready)>=2:selected=ready[:2]
 result=dict(phase='PAIR_SELECTED' if selected else 'WAITING_IDLE',npu_started=False,
  selected=selected,qualification_skipped_by_user=True,checked_at=datetime.now(timezone.utc).isoformat(),
  hosts=[{k:r[k] for k in ['host','occupancy','read_exit'] if k in r} for r in rows])
 (stage/'status.json').write_text(json.dumps(result,indent=2))
 if selected:break
 time.sleep(5)
if not selected:
 result['phase']='WAITING_IDLE_WINDOW_ENDED';(stage/'result.json').write_text(json.dumps(result,indent=2))
 print(json.dumps(result));raise SystemExit(0)
assert all(n['suffix'] not in [57,58] for n in selected)
bundle=Path('/dev/shm/tilexr-independent-mem-select-4abdd6b8-v1/bundle.tgz').read_bytes()
def deploy(node):
 code='import base64;exec(base64.b64decode('+repr(deploy64)+'))'
 command=shlex.join(['docker','exec','-i',node['container'],node['python'],'-c',code])
 p=ssh(node['suffix'],command,input=bundle,capture_output=True,timeout=80)
 (stage/('deploy-%d.stdout.log'%node['suffix'])).write_bytes(p.stdout)
 (stage/('deploy-%d.stderr.log'%node['suffix'])).write_bytes(p.stderr)
 try:r=json.loads(p.stdout)
 except ValueError:r=dict(status='MISSING_RECEIPT',remote_exit=p.returncode)
 return dict(node,deployment=r)
with ThreadPoolExecutor(max_workers=2) as pool:deployed=list(pool.map(deploy,selected))
result.update(phase='PREPARED_PAIR' if all(n['deployment'].get('status')=='PREPARED' for n in deployed) else 'PREPARE_FAILED',selected=deployed)
(stage/'result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
if result['phase']=='PREPARE_FAILED':raise SystemExit(1)
'''.replace('SCAN64',repr(scan64)).replace('DEPLOY64',repr(deploy64))
compile(remote,'prepare-new-machine-pair','exec')
selection=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=540))
(base/'new-machines-selected-v1.json').write_text(json.dumps(selection,indent=2),encoding='utf-8')
if selection['phase']=='WAITING_IDLE_WINDOW_ENDED':print(json.dumps(selection));raise SystemExit(0)
assert selection['phase']=='PREPARED_PAIR'
assert all(r['suffix'] not in [57,58] and r['deployment']['sha256']==build['sha256'] for r in selection['selected'])
nodes=[{k:r[k] for k in ['host','suffix','port','container','python']} for r in selection['selected']]
name='tilexr-newhosts-mem-%dto%d-v1'%(nodes[0]['suffix'],nodes[1]['suffix'])
config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,root='/dev/shm/tilexr-independent-mem-4abdd6b8-v1',
    revision=build['revision'],sha256=build['sha256'],nodes=nodes,master=nodes[0]['host'],
    control_port=52690,comm_port=52700,domain=37,sender_rank=0,qualification_skipped_by_user=True)
supervisor=(folder/'native_supervisor.py').read_text().replace('__CONFIG__',repr(config));compile(supervisor,'newhosts-supervisor','exec')
config['supervisor64']=base64.b64encode(supervisor.encode()).decode()
helper=(folder/'native_host_helper.py').read_text().replace('__CONFIG__',repr(config));compile(helper,'newhosts-helper','exec')
config['helper64']=base64.b64encode(helper.encode()).decode()
controller=(folder/'native_controller.py').read_text().replace('__CONFIG__',repr(config))
controller=controller.replace('deadline=time.monotonic()+900','deadline=time.monotonic()+300');compile(controller,'newhosts-controller','exec')
output=base/name;output.mkdir(exist_ok=False)
(output/'config.json').write_text(json.dumps({k:v for k,v in config.items() if not k.endswith('64')},indent=2),encoding='utf-8')
record=json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=1030))
record.update(qualification_skipped_by_user=True,source_local_device=0,target_local_devices=list(range(8)),
              both_hosts_changed=True,comparison_hosts=['7.248.102.57','7.248.102.58'])
(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
if record.get('status')=='PASS':
    with (output/'cases.csv').open('w',encoding='utf-8',newline='') as f:
        fields=['sender','peer','buffers','bytes','samples','p50_us','min_us','max_us']
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
        writer.writerows({key:row[key] for key in fields} for row in record['cases'])
record['evidence_saved']=str(output/'run.json')
print(json.dumps(record))
if record.get('npu_started') and record.get('status')!='PASS':raise SystemExit(1)
