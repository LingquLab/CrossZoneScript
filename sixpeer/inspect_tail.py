import json,subprocess
from pathlib import Path
from transport import find_ssh
remote=r'''
import json,pathlib,sys
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc');output=root/'full-tail-68d5bb6'
sys.path.insert(0,str(root/'scripts-tail'))
from health import check_cards_idle
result={'occupancy':check_cards_idle(),'owned_processes':[],'completed':[],'errors':[]}
index=output/'index.json'
if index.is_file():
 for item in json.loads(index.read_text()):
  row=item['row'];result['completed'].append({**{k:item[k] for k in ['profile','backend','repeat','bs','path']},'mean_us':row['slowest_rank']['mean_us'],'p95_us':row['slowest_rank']['p95_us'],'bytes_per_rank':row['bytes_per_rank'],'per_card_effective_GBps':row['per_card_effective_GBps']})
files=list(output.glob('*.log'))+list(output.glob('*/*/rank*.log'))+list(output.glob('*/*/clock-calibration/local0.log'))
seen=set()
for path in files:
 if not path.is_file():continue
 with path.open('rb') as f:
  f.seek(max(0,path.stat().st_size-5000));lines=f.read().decode('utf-8','replace').splitlines()
 messages=[line[:350] for line in lines if any(key in line.lower() for key in ['error','failed','assertion','timeout','exception'])][-3:]
 key=tuple(messages)
 if messages and key not in seen:
  seen.add(key);result['errors'].append({'path':str(path),'messages':messages})
result['errors']=result['errors'][:12]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode('utf-8','replace')
  if str(root) in cmd and any(x in cmd for x in ['ubx_ep16_first_hop','ubx_clock_calibrate','run_ep16_sixpeer.py','remote_tail.py']):result['owned_processes'].append({'pid':int(proc.name),'program':cmd.split()[0]})
 except OSError:pass
print(json.dumps(result))
'''
p=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=remote,text=True,capture_output=True,timeout=60)
assert p.returncode==0
result=json.loads(p.stdout)
path=Path('sixpeer-tail.stderr')
if path.is_file():result['saved_remote_error']=path.read_text(errors='replace').splitlines()[-8:]
print(json.dumps(result))
