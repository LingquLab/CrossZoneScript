"""Read latest clock rejection and saved process attribution; no replay."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
CODE=r'''
import json,subprocess
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v2/measurements-p4a-immediate32-clean-v2/reduce8-mem-w32-o6')
b=json.loads((root/'benchmark-receipt.json').read_text());lines=(root/'reduce8-mem-w32-o6-benchmark.log').read_text(errors='replace').splitlines()
clock=[s[:500] for s in lines if any(k in s for k in ['WARNING: clock alignment','held-out','valid samples','released early','deadline','Clock alignment is unverified'])][:5]
rows=[json.loads(s) for s in (root/'private-process-observations.jsonl').read_text().splitlines()]
a=[]
for i,r in enumerate(rows):
 if not r['unclassified_devices']:continue
 own=set(r.get('known_owner_ids',[]));counts={'linked_to_owner':0,'visible_unlinked':0,'not_visible':0}
 for pid,v in r.get('unclassified_identity_evidence',{}).items():
  if 'state' in v:counts['not_visible']+=1;continue
  ids={int(x) for key,value in v.items() if key in ['PPid','Tgid','NStgid'] for x in value.split()}
  counts['linked_to_owner' if ids&own else 'visible_unlinked']+=1
 a.append(dict(sample=i,devices=r['unclassified_devices'],counts=counts))
budgets=[]
for p in sorted(root.glob('results/**/combine-clock-deadline-budgets.json')):
 d=json.loads(p.read_text());budgets.append(d.get('max_total_ns'))
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'90.90.93.84','ssh':'local'}]}),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3);o=json.loads(q.stdout)['environments'][0]
r=dict(read_only=True,device_launch=False,test_reexecuted=False,status=b['status'],active=b.get('active'),clock_errors=clock,clock_budget_reports=len(budgets),max_clock_budget_ns=max((x for x in budgets if x is not None),default=None),process_evidence=a,current_occupancy=dict(status=o['status'],busy_or_unknown=[x['id'] for x in o['devices'] if x['state']!='idle']))
s=json.dumps(r,separators=(',',':'));assert len(s.encode())<=4096;print(s)
'''
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=100)
Path('clock-owner-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read failed; inspect saved local stderr'
assert len(q.stdout.encode())<=4096
print(q.stdout.strip())
