"""Read saved smoke evidence only; do not replay or interrupt workloads."""
import json,subprocess
from pathlib import Path
from transport import find_ssh
remote=r'''
import json,pathlib,subprocess
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc/smoke-modes-03592af')
result={'index':json.loads((root/'index.json').read_text()) if (root/'index.json').exists() else [],'receipt':json.loads((root/'receipt.json').read_text()) if (root/'receipt.json').exists() else None,'logs':[]}
for path in sorted(root.glob('*.log')):
 lines=path.read_text(errors='replace').splitlines()
 result['logs'].append({'name':path.name,'bytes':path.stat().st_size,'tail':lines[-8:]})
p=subprocess.run(['ps','-eo','pid,args'],capture_output=True,text=True,timeout=10)
result['active']=[line.strip() for line in p.stdout.splitlines() if '/root/ubx-sixpeer-e5c3f2fc/' in line and any(x in line for x in ['remote_modes_smoke.py','run_ep16_sixpeer.py','ubx_ep16_first_hop','ubx_clock_calibrate'])][:24]
print(json.dumps(result))
'''
p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -'],input=remote,text=True,capture_output=True,timeout=60)
assert p.returncode==0,'Read-only smoke inspection failed'
print(json.dumps(json.loads(p.stdout)))
