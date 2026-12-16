"""Recover the completed pure TileXR result and repair only CSV export; never launch an NPU job."""
import csv
import json
from pathlib import Path
from statistics import median
import sys

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
base=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
selected=json.loads((base/'direct-selected-pair-v1.json').read_text(encoding='utf-8'))
nodes=selected['selected'];assert len(nodes)==2
name='tilexr-direct-mem-%dto%d-v1'%(nodes[0]['suffix'],nodes[1]['suffix'])
output=base/name
record=json.loads((output/'run.json').read_text(encoding='utf-8'))
assert record['status']=='PASS' and record['npu_started'] is True and record['ranks_verified']==16
assert len(record['cleanup'])==2 and all(r['owned_remaining']==0 for r in record['cleanup'])
assert len(record['cases'])==16 and {(r['peer'],r['buffers']) for r in record['cases']}=={(p,b) for p in range(8,16) for b in [1,2]}
with (output/'cases.csv').open('w',encoding='utf-8',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=['sender','peer','buffers','bytes','samples','p50_us','min_us','max_us'])
    writer.writeheader();writer.writerows({k:row[k] for k in writer.fieldnames} for row in record['cases'])
remote='''import json
from pathlib import Path
name=NAME
p=Path('/dev/shm')/('tilexr-native-controller-'+name)/'result.json'
r=json.loads(p.read_text())
assert r['status']=='PASS' and len(r['cleanup'])==2 and all(x['owned_remaining']==0 for x in r['cleanup'])
from statistics import median
samples=[row for node in r['states'] for row in node.get('samples',[])]
assert len(samples)==80
summaries=[]
for b in [1,2]:
 for peer in range(8,16):
  rows=[s for s in samples if s['peer']==peer and s['buffers']==b]
  assert len(rows)==5 and {s['sample'] for s in rows}==set(range(5))
  summaries.append(dict(peer=peer,target_local_device=peer%8,buffers=b,bytes=61440,
   p50_us=median(s['total_us'] for s in rows),drain_p50_us=median(s['drain_us'] for s in rows),
   pipe_all_p50_us=median(s['pipe_all_us'] for s in rows),samples=5,
   min_us=min(s['total_us'] for s in rows),max_us=max(s['total_us'] for s in rows)))
print(json.dumps(dict(status='PASS',npu_started=False,read_only=True,run_id=r['run_id'],selected=r['selected'],
 ranks_verified=r['ranks_verified'],performance_contended=r.get('performance_contended',False),
 cleanup=r['cleanup'],cases=summaries)))
'''.replace('NAME',repr(name))
compile(remote,'read-completed-native-result','exec')
verified=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=25))
assert verified['selected']==record['selected'] and len(verified['cases'])==16
for row in verified['cases']:
    original=next(r for r in record['cases'] if (r['peer'],r['buffers'])==(row['peer'],row['buffers']))
    assert abs(original['p50_us']-row['p50_us'])<0.0011
verified['new_benchmark_started']=False
verified['export_repaired']=True
verified['original_execution_note']='Native execution and verification passed; the original task failed while exporting CSV.'
verified['qualification_skipped_by_user']=True
verified['source_revision']='f97c02867c450c66318ab9046a62079ff6f4c113'
verified['source_local_device']=0
verified['rounds_per_rank']=112
path=output/'verified-result.json'
path.write_text(json.dumps(verified,indent=2),encoding='utf-8')
verified['evidence_saved']=str(path)
print(json.dumps(verified))
