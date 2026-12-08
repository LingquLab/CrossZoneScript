import json,subprocess
from pathlib import Path
from transport import find_ssh
remote=r'''
import json,pathlib,time
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc');phase=root/'formal-a-4096'
r={'host':'90.90.93.188','phase':'a-4096','expected_cases':12,'completed_cases':0,'rows':[],'active':[],'errors':[]}
index=phase/'index.json'
if index.is_file():
 for attempt in range(3):
  try:data=json.loads(index.read_text());break
  except json.JSONDecodeError:
   if attempt==2:raise
   time.sleep(0.1)
 r['completed_cases']=len(data)
 for item in data:
  row=item['row'];r['rows'].append({key:row[key] for key in ['backend','repeat','bs_label','bytes_per_rank','slowest_rank','per_card_effective_GBps']})
r['phase_receipt_exists']=(phase/'receipt.json').is_file()
import sys
sys.path.insert(0,str(root/'scripts-a-4096'))
from health import check_cards_idle
r['occupancy']=check_cards_idle()
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode('utf-8','replace')
  if str(root) in cmd and any(x in cmd for x in ['ubx_ep16_first_hop','ubx_clock_calibrate','run_ep16_sixpeer.py','remote_phase.py']):r['active'].append({'pid':int(proc.name),'program':cmd.split()[0]})
 except OSError:pass
for path in sorted(phase.glob('*.log'),key=lambda p:p.stat().st_mtime)[-2:]:
 with path.open('rb') as f:
  f.seek(max(0,path.stat().st_size-3000));lines=f.read().decode('utf-8','replace').splitlines()
 errors=[line[:300] for line in lines if any(word in line.lower() for word in ['error','failed','exception','timeout'])][-3:]
 r['errors'].append({'file':path.name,'errors':errors})
print(json.dumps(r))
'''
p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -'],input=remote,text=True,capture_output=True,timeout=40)
assert p.returncode==0
result=json.loads(p.stdout)
error=Path('sixpeer188-a-4096.stderr')
if error.is_file():result['saved_remote_error']=error.read_text(errors='replace').splitlines()[-8:]
print(json.dumps(result))
