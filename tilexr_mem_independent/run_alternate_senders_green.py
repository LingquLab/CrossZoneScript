"""Change only the sending NPU to local devices 1 and 4; reuse the exact native binary and receive sweep."""
import base64
import csv
import json
from pathlib import Path
import sys
import time

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
selection=json.loads((base/'direct-selected-pair-v1.json').read_text(encoding='utf-8'))
nodes=selection['selected']
assert [n['suffix'] for n in nodes]==[57,58]
previous=base/'tilexr-direct-mem-57to58-v1/verified-result.json'
verified=json.loads(previous.read_text(encoding='utf-8'))
assert verified['status']=='PASS' and verified['ranks_verified']==16
assert len(verified['cleanup'])==2 and all(c['owned_remaining']==0 for c in verified['cleanup'])
prepared=json.loads((base/'prepare-v1.json').read_text(encoding='utf-8'))['build']
assert prepared['status']=='PREPARED' and prepared['revision']=='f97c02867c450c66318ab9046a62079ff6f4c113'
state_path=base/'alternate-senders-v1.json'
with state_path.open('x',encoding='utf-8') as f:f.write(json.dumps(dict(phase='STARTING',cases=[])))
started=time.monotonic();results=[]
for sender in [1,4]:
    remaining=2100-(time.monotonic()-started)
    if remaining<650:
        results.append(dict(sender_local_device=sender,phase='BATCH_BUDGET_ENDED',npu_started=False));break
    name='tilexr-direct-mem-src%d-57to58-v1'%sender
    idle_budget=min(300,int(remaining)-650)
    config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,revision=prepared['revision'],
        root='/dev/shm/tilexr-independent-mem-4abdd6b8-v1',nodes=nodes,master=nodes[0]['host'],
        control_port=52690,comm_port=52700,domain=37,sha256=prepared['sha256'],
        sender_rank=sender,qualification_skipped_by_user=True)
    supervisor=(folder/'native_supervisor.py').read_text().replace('__CONFIG__',repr(config))
    compile(supervisor,'alternate-sender-supervisor','exec')
    config['supervisor64']=base64.b64encode(supervisor.encode()).decode()
    helper=(folder/'native_host_helper.py').read_text().replace('__CONFIG__',repr(config))
    compile(helper,'alternate-sender-helper','exec')
    config['helper64']=base64.b64encode(helper.encode()).decode()
    controller=(folder/'native_controller.py').read_text().replace('__CONFIG__',repr(config))
    controller=controller.replace('deadline=time.monotonic()+900','deadline=time.monotonic()+'+str(idle_budget))
    compile(controller,'alternate-sender-controller','exec')
    output=base/name;output.mkdir(exist_ok=False)
    (output/'config.json').write_text(json.dumps({k:v for k,v in config.items() if not k.endswith('64')},indent=2),encoding='utf-8')
    state_path.write_text(json.dumps(dict(phase='RUNNING_CASE',current=name,sender_local_device=sender,cases=results),indent=2),encoding='utf-8')
    record=json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=idle_budget+650))
    record.update(source_local_device=sender,target_local_devices=list(range(8)),qualification_skipped_by_user=True)
    (output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
    if record.get('status')=='PASS':
        assert record['ranks_verified']==16 and len(record['cases'])==16
        with (output/'cases.csv').open('w',encoding='utf-8',newline='') as f:
            fields=['sender','peer','buffers','bytes','samples','p50_us','min_us','max_us']
            writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
            writer.writerows({key:row[key] for key in fields} for row in record['cases'])
    record['evidence_saved']=str(output/'run.json')
    results.append(record)
    state_path.write_text(json.dumps(dict(phase='CASE_FINISHED',cases=results),indent=2),encoding='utf-8')
    if record.get('status')!='PASS':break
    assert len(record['cleanup'])==2 and all(c['owned_remaining']==0 for c in record['cleanup'])
    if sender!=4:time.sleep(60)
result=dict(phase='FINISHED',status='PASS' if len(results)==2 and all(r.get('status')=='PASS' for r in results) else 'NOT_PASS',
            selected=[n['host'] for n in nodes],cases=results,evidence_saved=str(state_path))
state_path.write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result))
if result['status']!='PASS' and not all(r.get('npu_started') is False for r in results):raise SystemExit(1)
