"""Run the standalone MEM batch after a retained matching qualification and fresh admission gate."""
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
selected=json.loads((base/'selected-pair-v1.json').read_text(encoding='utf-8'))
assert selected['phase']=='PREPARED_PAIR'
nodes=[{k:n[k] for k in ('host','port','container','python','suffix')} for n in selected['selected']]
assert len(nodes)==2 and all(n['suffix'] in range(53,69) for n in nodes)
qualification=json.loads((base/'qualification-passed.json').read_text(encoding='utf-8'))
assert qualification['status']=='PASS' and qualification['mode']=='aiv_only'
assert qualification['selected']==[n['host'] for n in nodes]
assert qualification['containers']==[n['container'] for n in nodes]
assert qualification['sdk']==['/usr/local/Ascend/cann-9.3.0.P257']*2
assert qualification['devices']==[list(range(8))]*2
assert len(qualification['cleanup'])==2 and all(r['owned_remaining']==0 for r in qualification['cleanup'])
remaining=max(0,60-(time.time()-qualification['ended']))
if remaining:time.sleep(min(60,remaining))
name='tilexr-independent-mem-%dto%d-v1'%(nodes[0]['suffix'],nodes[1]['suffix'])
config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,revision='f97c02867c450c66318ab9046a62079ff6f4c113',
 root='/dev/shm/tilexr-independent-mem-4abdd6b8-v1',nodes=nodes,master=nodes[0]['host'],
 control_port=52690,comm_port=52700,domain=37,sha256=selected['selected'][0]['deployment']['sha256'])
assert all(n['deployment']['sha256']==config['sha256'] for n in selected['selected'])
supervisor=(folder/'native_supervisor.py').read_text().replace('__CONFIG__',repr(config))
compile(supervisor,'native-supervisor','exec')
config['supervisor64']=base64.b64encode(supervisor.encode()).decode()
helper=(folder/'native_host_helper.py').read_text().replace('__CONFIG__',repr(config))
compile(helper,'native-helper','exec')
config['helper64']=base64.b64encode(helper.encode()).decode()
controller=(folder/'native_controller.py').read_text().replace('__CONFIG__',repr(config))
compile(controller,'native-controller','exec')
output=base/name;output.mkdir(exist_ok=False)
(output/'config.json').write_text(json.dumps({k:v for k,v in config.items() if not k.endswith('64')},indent=2),encoding='utf-8')
record=json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=1630))
(output/'run.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
if record.get('status')=='PASS':
    assert record['ranks_verified']==16 and len(record['cases'])==16
    path=output/'cases.csv'
    with path.open('w',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=['sender','peer','buffers','bytes','samples','p50_us','min_us','max_us'])
        writer.writeheader();writer.writerows({k:row[k] for k in writer.fieldnames} for row in record['cases'])
record['evidence_saved']=str(output/'run.json')
print(json.dumps(record))
if record.get('npu_started') and record.get('status')!='PASS':raise SystemExit(1)
