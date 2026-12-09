"""Read current NPU occupancy and the Gate0 admission/post-exit snapshots."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import datetime,json,re,subprocess,time
from pathlib import Path
base=Path('/root/deepep-build-validation/ep16-wave-p3-gate0-b9eaad1-host81-bs256-v1')
r=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.81',current=[],saved_cases=[])
def compact(s):
 if not s:return None
 return dict(status=s.get('status'),busy_or_unknown=[d['id'] for d in s.get('devices',[]) if d['state']!='idle'],checked_at_utc=s.get('checked_at_utc'))
for kind in ['plain','profile']:
 p=json.loads((base/kind/'benchmark-receipt.json').read_text())
 item=dict(kind=kind,status=p['status'],active=p.get('active'),before=compact(p.get('current_occupancy')),after=compact(p.get('post_occupancy')))
 if p.get('active'):item['process_exists']=Path('/proc/'+str(p['active']['pid'])).exists()
 log=base/kind/(p['phase']+'-benchmark.log')
 lines=log.read_text(errors='replace').splitlines()
 item['rank6_errors']=[s[:280] for s in lines if '[rank6]' in s and any(x in s for x in ['Error','[ERROR]','failed','PID:'])][:3]
 r['saved_cases'].append(item)
assert all(s['active'] is None for s in r['saved_cases']),'Own case remains active; do not classify occupancy as external'
for attempt in range(2):
 inventory={'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'90.90.93.81','ssh':'local'}]}
 q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)
 assert q.returncode in (0,1,3)
 d=json.loads(q.stdout)['environments'][0]
 r['current'].append(dict(status=d['status'],busy_or_unknown=[x['id'] for x in d['devices'] if x['state']!='idle'],checked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat()))
 if attempt==0:time.sleep(5)
# A bounded basic status query is visibility evidence, not proof of exclusive use.
q=subprocess.run(['npu-smi','info','-i','6'],capture_output=True,text=True,timeout=20)
(base/'device6-status.txt').write_text(q.stdout)
r['device6_status']=dict(exit_code=q.returncode,raw_preview=q.stdout[:700],raw_saved=str(base/'device6-status.txt'))
r['limits']='Pre/post snapshots cannot prove continuous exclusive occupancy during the graph. Busy now does not by itself establish that another user caused the prior failure.'
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=4096
print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=150)
Path('host81-occupancy-overlap.stdout.log').write_text(q.stdout);Path('host81-occupancy-overlap.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read-only occupancy check failed; preserve query output'
assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
