import json,subprocess
from pathlib import Path
from transport import find_ssh
remote=Path(__file__).with_name('health.py').read_text()+r'''
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc/formal-modes-a-4096-tail1/p12-mem-r0-bs512/repeat0-bs512')
logs=[]
for path in sorted((root/'clock-calibration').glob('*.log')):
 lines=path.read_text(errors='replace').splitlines()
 logs.append({'name':path.name,'bytes':path.stat().st_size,'tail':[line[:700] for line in lines[-5:]]})
print(json.dumps({'clock_logs':logs,'timing_files':len(list(root.glob('rank*.timings.jsonl'))),'occupancy':check_cards_idle()}))
'''
p=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=remote,text=True,capture_output=True,timeout=100)
assert p.returncode==0
print(json.dumps(json.loads(p.stdout)))
