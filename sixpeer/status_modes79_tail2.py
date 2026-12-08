"""Inspect failed formal phase and preserve all completed cases."""
import json,subprocess
from pathlib import Path
from transport import find_ssh
remote=Path(__file__).with_name('health.py').read_text()+r'''
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc/formal-modes-a-4096-tail2')
records=json.loads((root/'index.json').read_text()) if (root/'index.json').exists() else []
keys=['peers','backend','repeat','bs_label','tokens_per_peer','bytes_per_rank','slowest_rank']
result={'completed':[{key:item['row'][key] for key in keys} for item in records],'receipt_exists':(root/'receipt.json').exists(),'logs':[],'occupancy':check_cards_idle()}
for path in sorted(root.glob('*.log')):
 lines=path.read_text(errors='replace').splitlines()
 errors=[line[:800] for line in lines if not line.startswith('{') and any(w in line.lower() for w in ['error','failed','traceback','timeout','assert'])]
 if errors or not lines:result['logs'].append({'path':str(path),'bytes':path.stat().st_size,'errors':errors[-8:]})
for path in sorted(root.glob('*-occupancy.json')):
 states=json.loads(path.read_text());state=states[-1] if isinstance(states,list) else states
 if not state.get('idle16'):result.setdefault('non_idle',[]).append({'name':path.name,'state':state})
result['clock_errors']=[]
for path in sorted(root.glob('*/repeat*/clock-calibration/*.log')):
 lines=path.read_text(errors='replace').splitlines()
 errors=[line[:500] for line in lines if any(key in line.lower() for key in ['error','failed','set device:','timeout'])]
 if errors:result['clock_errors'].append({'path':str(path),'errors':errors[-4:]})
result['clock_errors']=result['clock_errors'][:16]
p=subprocess.run(['ps','-eo','pid,args'],capture_output=True,text=True,timeout=10)
result['active']=[line.strip() for line in p.stdout.splitlines() if '/root/ubx-sixpeer-e5c3f2fc/' in line and any(x in line for x in ['remote_modes_phase.py','run_ep16_sixpeer.py','ubx_ep16_first_hop','ubx_clock_calibrate'])][:20]
print(json.dumps(result))
'''
p=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=remote,text=True,capture_output=True,timeout=100)
assert p.returncode==0,'Read-only phase inspection failed'
result=json.loads(p.stdout)
print(json.dumps(result))
