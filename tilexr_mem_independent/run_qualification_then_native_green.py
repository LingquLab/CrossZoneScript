"""Qualify the prepared pair once, then run the pure TileXR MEM batch if correctness passes."""
import base64
import contextlib
import io
import json
from pathlib import Path
import runpy
import sys

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
selected=json.loads((base/'selected-pair-v1.json').read_text(encoding='utf-8'))
prepared=json.loads((base/'qualification-prepared-v1.json').read_text(encoding='utf-8'))
assert selected['phase']=='PREPARED_PAIR' and prepared['all_prepared']
nodes=[{k:n[k] for k in ('host','port','container','python','suffix')} for n in selected['selected']]
assert [r['host'] for r in prepared['nodes']]==[r['host'] for r in nodes]
assert len({r['source_manifest_sha256'] for r in prepared['nodes']})==1
assert len({json.dumps(r['binary_sha256'],sort_keys=True) for r in prepared['nodes']})==1
name='tilexr-official-%dto%d-v1'%(nodes[0]['suffix'],nodes[1]['suffix'])
config=dict(name=name,run_id='tilexr-4abdd6b8-'+name,attempt='v1',
 master_root='/dev/shm/tilexr-qualification-master-4abdd6b8-v1',
 controller_root='/dev/shm/tilexr-qualification-controller-4abdd6b8-v1',root='/dev/shm/tilexr-independent-mem-4abdd6b8-v1',
 nodes=nodes,control_port=52690,comm_port=52700,domain=37)
rank=(folder/'qualification_rank.py').read_text().replace('__CONFIG__',repr(config))
compile(rank,'official-rank-wrapper','exec')
config['rank64']=base64.b64encode(rank.encode()).decode()
master=(folder/'qualification_master.py').read_text().replace('__CONFIG__',repr(config))
compile(master,'official-mpi-master','exec')
config['master64']=base64.b64encode(master.encode()).decode()
helper=(folder/'native_host_helper.py').read_text().replace('__CONFIG__',repr(config))
compile(helper,'qualification-ownership-helper','exec')
config['helper64']=base64.b64encode(helper.encode()).decode()
controller=(folder/'qualification_controller.py').read_text().replace('__CONFIG__',repr(config))
compile(controller,'official-qualification-controller','exec')
qualification_path=base/'qualification-run-v1.json'
assert not qualification_path.exists(),'A retained qualification attempt exists; inspect and reuse it instead of replaying'
result=json.loads(run_jump('python3 -',input_data=controller.encode(),timeout=900))
result['test_builds']=prepared['nodes']
qualification_path.write_text(json.dumps(result,indent=2),encoding='utf-8')
if result.get('status')!='PASS':
    result['evidence_saved']=str(qualification_path)
    print(json.dumps(result))
    if result.get('phase')!='WAITING_IDLE_WINDOW_ENDED':raise SystemExit(1)
    raise SystemExit(0)
with (base/'qualification-passed.json').open('x',encoding='utf-8') as f:f.write(json.dumps(result,indent=2))
# This entry checks the retained qualification identity and cleanup again before its own admission gate.
with contextlib.redirect_stdout(io.StringIO()) as output:
    runpy.run_path(str(folder/'run_native_green.py'),run_name='__main__')
native=json.loads(output.getvalue())
print(json.dumps(dict(qualification_status='PASS',qualification_evidence=str(qualification_path),native=native)))
