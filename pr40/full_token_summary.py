"""Export a compact numeric summary; full traces remain green-local."""
from pathlib import Path
import json, statistics
root=Path('pr40-full-c0aaad4')
rows={}
for p in root.glob('*.json'):
 if p.name.endswith('-occupancy.json'):continue
 parts=p.stem.split('-'); mode,backend=parts[-2:]
 records=sorted(json.loads(p.read_text()),key=lambda r:r['rank'])
 assert [r['rank'] for r in records]==list(range(64))
 rows[mode,backend]=records
assert len(rows)==4
med=lambda xs:round(statistics.median(xs),3)
fields=['kernel_anchor','weight_exit','reduce_enter','reduce_poll_enter','poll_epilogue_complete','shared_gate_enter','shared_gate_ready','metadata_wait_enter','metadata_wait_complete','first_payload_attempt','first_output_store_issue','output_drain_complete']
report={'schema':'each pair is MEM,URMA; stage timestamps use each launch reference','modes':{}}
for mode in ('normal','released'):
 m,u=rows[mode,'mem'],rows[mode,'urma']
 assert all(a['inputs']==b['inputs'] for a,b in zip(m,u))
 pair={}
 for name in fields:
  vals=[[r['lanes']['AIV0:0']['stages'][name] for r in arm] for arm in (m,u)]
  pair[name]=[med([v for v in x if v is not None]) if any(v is not None for v in x) else None for x in vals]
 intervals={}
 for a,b in [('reduce_poll_enter','shared_gate_ready'),('metadata_wait_enter','metadata_wait_complete'),('weight_exit','reduce_poll_enter')]:
  arms=[]
  for arm in (m,u):
   spans=[r['lanes']['AIV0:0']['stages'] for r in arm]
   vals=[s[b]-s[a] for s in spans if s[a] is not None and s[b] is not None]
   arms.append(med(vals) if vals else None)
  intervals[a+'->'+b]=arms
 token={}
 for t in ('0','127'):
  token[t]=[[med(r['tokens'][t][i] for r in arm) for i in (4,0,2,3)] for arm in (m,u)]
 blocks={}
 for block in ('0','3','5','6'):
  blocks[block]=[]
  for arm in (m,u):
   vals=[]
   for r in arm:
    stamps=[l['blocks'][block]['last_fix_complete'] for name,l in r['lanes'].items() if name.startswith('AIV1:')]
    stamps=[s for s in stamps if s is not None]
    if stamps:vals.append(max(stamps))
   blocks[block].append(med(vals) if vals else None)
 report['modes'][mode]={'token0_AIV0_stages':pair,'interval_medians':intervals,'tokens_firstAttempt_attempt_vfIssue_confirm':token,'max_local_fix_complete_by_block':blocks,'first_confirm':[med(r['first_marks'][3] for r in arm) for arm in (m,u)]}
report['saved_arms']=len(rows)
out=json.dumps(report,separators=(',',':'))
assert len(out.encode())<5000
print(out)
