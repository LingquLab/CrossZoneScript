"""Summarize completed clock-aligned planning comparisons and verify their retained trace manifests read-only."""
import argparse
import hashlib
import json
from pathlib import Path
import re

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
candidate=cfg['candidate'];assert re.fullmatch('[0-9a-f]{40}',candidate)
namespace=Path('ep32-planning-'+candidate[:7])
state=json.loads((namespace/'matrix-state.json').read_text(encoding='utf-8'))
assert state['candidate']==candidate
rows=[];verified_traces=0
for bs in (32,64,128,256):
 for mode in ('full','core-total'):
  pair=[c for c in state['cases'] if c['bs']==bs and c['profile_mode']==mode]
  if not pair: continue
  assert len(pair)==2 and pair[0]['revision']=='1107ece6670fb233f4dd70d35f018560d2ffb428' and pair[1]['revision']==candidate
  assert all(c['passed'] and c['test_harness_revision']==cfg['harness'] and c['trace_count']==32 and c['last_trace_round']==59 for c in pair)
  assert pair[0]['traffic']==pair[1]['traffic']
  if mode=='full': assert pair[0]['mte_issue_counts']==pair[1]['mte_issue_counts'] and len(pair[0]['mte_issue_counts'])==1536
  for case in pair:
   destination=Path(case['trace_destination'])
   manifest=json.loads((destination/'manifest.json').read_text(encoding='utf-8'))
   assert manifest['revision']==case['revision'] and manifest['round']==59 and manifest['bs']==bs and manifest['profile_mode']==mode
   assert sorted(t['rank'] for t in manifest['traces'])==list(range(32))
   for trace in manifest['traces']:
    path=destination/trace['file'];raw=path.read_bytes()
    assert hashlib.sha256(raw).hexdigest()==trace['sha256']
    data=json.loads(raw)
    assert data['metadata']['test_harness_revision']==cfg['harness'] and data['metadata']['round']==59
    verified_traces+=1
  before=pair[0]['slowest_rank'];after=pair[1]['slowest_rank']
  rows.append(dict(bs=bs,mode=mode,baseline_mean_us=before['mean_us'],candidate_mean_us=after['mean_us'],
       reduction_percent=(before['mean_us']-after['mean_us'])/before['mean_us']*100,
       baseline_p95_us=before['p95_us'],candidate_p95_us=after['p95_us'],traffic_equal=True))
result=dict(status=state['status'],stage=state['stage'],baseline='1107ece6670fb233f4dd70d35f018560d2ffb428',
 candidate=candidate,test_harness_revision=cfg['harness'],comparisons=rows,verified_trace_count=verified_traces,
 destination=str(Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')/('ep32-planning-'+candidate[:7]+'-round59')),
 complete=len(rows)==8 and state['status']=='EXITED')
if state.get('error'): result['error']=state['error']
print(json.dumps(result,separators=(',',':')))
