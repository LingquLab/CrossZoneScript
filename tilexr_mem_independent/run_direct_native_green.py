"""Run only the requested pure TileXR MEM reproduction; the user explicitly waived HCCL/MPI qualification."""
import base64
import csv
import json
from pathlib import Path
import sys

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
prepared=json.loads((base/'prepare-v1.json').read_text(encoding='utf-8'))
assert prepared['build']['status']=='PREPARED' and prepared['build']['revision']=='f97c02867c450c66318ab9046a62079ff6f4c113'
# All prior attempts stopped before any NPU qualification. Preserve their evidence and require cleanup.
prior=json.loads((base/'qualification-run-v3.json').read_text(encoding='utf-8'))
assert prior['npu_started'] is False
assert len(prior['cleanup'])==2 and all(row['owned_remaining']==0 for row in prior['cleanup'])
assert prior['coordinator_cleanup']['owned_remaining']==0
scan64=base64.b64encode((folder.parent/'ep_transport_direction/scan_available_node.py').read_bytes()).decode()
remote='''from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime,timezone
import base64,json,shlex,subprocess,time
code64=SCAN64
stage=Path('/dev/shm/tilexr-direct-selection-4abdd6b8-v1');stage.mkdir(exist_ok=False)
def read(suffix):
 code='import base64;exec(base64.b64decode('+repr(code64)+'))'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),
  'python3 -c '+shlex.quote(code)+' '+str(suffix)],capture_output=True,text=True,timeout=90)
 if p.returncode:return dict(suffix=suffix,host='7.248.102.'+str(suffix),read_exit=p.returncode)
 row=json.loads(p.stdout);row['suffix']=suffix;return row
deadline=time.monotonic()+600
selected=[]
while time.monotonic()<deadline:
 with ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(read,[57,58,59]))
 lookup={r['suffix']:r for r in rows}
 for left,right in [(57,58),(58,59),(57,59)]:
  candidates=[lookup[left],lookup[right]]
  if not all(r.get('occupancy')=='idle' for r in candidates):continue
  runtimes=[]
  for r in candidates:
   envs=[c for c in r.get('test_containers',[]) if c['container']=='deepep_test' and c.get('probe_exit')==0
    and c.get('sdk')=='/usr/local/Ascend/cann-9.3.0.P257' and c.get('device_nodes')==list(range(8))]
   if not envs:break
   c=envs[0];runtimes.append(dict(host=r['host'],suffix=r['suffix'],port=22,container=c['container'],python=c['executable']))
  if len(runtimes)==2:selected=runtimes;break
 record=dict(checked_at=datetime.now(timezone.utc).isoformat(),phase='PAIR_SELECTED' if selected else 'WAITING_IDLE',
  npu_started=False,qualification_skipped_by_user=True,selected=selected,
  hosts=[{k:r[k] for k in ['host','occupancy','read_exit'] if k in r} for r in rows])
 (stage/'status.json').write_text(json.dumps(record,indent=2))
 if selected:break
 time.sleep(5)
if not selected:record['phase']='WAITING_IDLE_WINDOW_ENDED'
(stage/'result.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
'''.replace('SCAN64',repr(scan64))
compile(remote,'direct-native-machine-selection','exec')
selection=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=720))
(base/'direct-selected-pair-v1.json').write_text(json.dumps(selection,indent=2),encoding='utf-8')
if not selection['selected']:
    print(json.dumps(selection));raise SystemExit(0)
nodes=selection['selected']
name='tilexr-direct-mem-%dto%d-v1'%(nodes[0]['suffix'],nodes[1]['suffix'])
config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,revision=prepared['build']['revision'],
 root='/dev/shm/tilexr-independent-mem-4abdd6b8-v1',nodes=nodes,master=nodes[0]['host'],
 control_port=52690,comm_port=52700,domain=37,sha256=prepared['build']['sha256'],
 qualification_skipped_by_user=True)
supervisor=(folder/'native_supervisor.py').read_text().replace('__CONFIG__',repr(config))
compile(supervisor,'direct-native-supervisor','exec')
config['supervisor64']=base64.b64encode(supervisor.encode()).decode()
helper=(folder/'native_host_helper.py').read_text().replace('__CONFIG__',repr(config))
compile(helper,'direct-native-helper','exec')
config['helper64']=base64.b64encode(helper.encode()).decode()
controller=(folder/'native_controller.py').read_text().replace('__CONFIG__',repr(config))
controller=controller.replace('deadline=time.monotonic()+900','deadline=time.monotonic()+300')
compile(controller,'direct-native-controller','exec')
output=base/name;output.mkdir(exist_ok=False)
(output/'config.json').write_text(json.dumps({k:v for k,v in config.items() if not k.endswith('64')},indent=2),encoding='utf-8')
record=json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=1030))
record['qualification_skipped_by_user']=True
record['source_local_device']=0
record['target_local_devices']=list(range(8))
(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
if record.get('status')=='PASS':
    with (output/'cases.csv').open('w',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=['sender','peer','buffers','bytes','samples','p50_us','min_us','max_us'])
        writer.writeheader();writer.writerows({k:row[k] for k in writer.fieldnames} for row in record['cases'])
record['evidence_saved']=str(output/'run.json')
print(json.dumps(record))
if record.get('npu_started') and record.get('status')!='PASS':raise SystemExit(1)
