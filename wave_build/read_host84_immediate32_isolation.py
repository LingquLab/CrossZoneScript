"""Inspect saved occupancy evidence; export only classifications and counts."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
CODE=r'''
import json,subprocess
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v2/measurements-p4a-immediate32-v1/reduce8-mem-w32-o6')
b=json.loads((root/'benchmark-receipt.json').read_text())
rows=[json.loads(s) for s in (root/'private-process-observations.jsonl').read_text().splitlines()]
affected=[(i,x) for i,x in enumerate(rows) if x['unclassified_devices']]
summary=[]
for i,x in affected:
 counts={'matching_case':0,'other_live':0,'no_longer_present':0,'unreadable':0}
 ids={p for dev in x['unclassified_devices'] for p in x['device_processes'].get(str(dev),[])}
 for pid in ids:
  proc=Path('/proc')/str(pid)
  if not proc.exists():counts['no_longer_present']+=1;continue
  try:
   cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
   counts['matching_case' if str(root) in cmd else 'other_live']+=1
  except OSError:counts['unreadable']+=1
 summary.append(dict(sample=i,seconds_since_first=round(x['monotonic']-rows[0]['monotonic'],1),devices=x['unclassified_devices'],process_counts=counts))
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'90.90.93.84','ssh':'local'}]}),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3)
o=json.loads(q.stdout)['environments'][0]
r=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.84',status=b['status'],active=b.get('active'),samples=len(rows),affected_samples=summary,current_occupancy=dict(status=o['status'],busy_or_unknown=[x['id'] for x in o['devices'] if x['state']!='idle']),limit='Saved samples lack owner identity sets; absent processes cannot be retrospectively attributed with certainty.')
s=json.dumps(r,separators=(',',':'));assert len(s.encode())<=4096;print(s)
'''
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=100)
Path('immediate32-isolation.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Isolation read failed; inspect saved local stderr'
assert len(q.stdout.encode())<=4096
print(q.stdout.strip())
