"""Validate P2 BS512 only after its exact-header build and consecutive idle checks."""
import json, pathlib, subprocess, sys
from transport import find_ssh
here=pathlib.Path(__file__).parent
remote=(here/'p0_occupancy_helpers.py').read_text()+'\n'+(here/'p2_stage_submit51279_v3_remote.py').read_text()
p=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=remote,text=True,capture_output=True,timeout=1100)
print(p.stdout.strip())
if p.returncode:
    if p.stdout.strip().startswith('{'):
        row=json.loads(p.stdout)
        detail=json.dumps({k:row.get(k) for k in ['status','error','stopped_for_interference','stopped_for_occupancy','cases']})
    else:
        detail=p.stderr
    print('P2 validation failed; preserve receipt: '+detail[-1600:],file=sys.stderr)
    sys.exit(1)
