import json,subprocess
from transport import find_ssh
remote=r'''
import json,pathlib,sys,time
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc');phase=root/'formal-a-4096'
sys.path.insert(0,str(root/'scripts-a-4096'))
from health import check_cards_idle
r={'clock_errors':[],'occupancy':[]}
seen=set()
for path in sorted(phase.glob('*/*/clock-calibration/local*.log')):
 with path.open('rb') as f:
  f.seek(max(0,path.stat().st_size-4000));lines=f.read().decode('utf-8','replace').splitlines()
 errors=[line[:350] for line in lines if any(x in line.lower() for x in ['error','fail','exception','timeout','ready'])][-4:]
 key=tuple(errors)
 if errors and key not in seen:seen.add(key);r['clock_errors'].append({'file':str(path),'errors':errors})
r['clock_errors']=r['clock_errors'][:8]
deadline=time.monotonic()+120
while True:
 state=check_cards_idle();r['occupancy'].append({'time':time.time(),**state})
 if state['idle16'] or time.monotonic()>=deadline:break
 time.sleep(5)
r['idle16']=state['idle16']
print(json.dumps(r))
'''
p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -'],input=remote,text=True,capture_output=True,timeout=180)
assert p.returncode==0
print(json.dumps(json.loads(p.stdout)))
