import concurrent.futures,json,subprocess
from pathlib import Path
from transport import find_ssh
remote=r'''
import json,pathlib,sys
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc');phase=root/'formal-a-4096-r2'
r={'files':[],'completed':[],'active':[]}
index=phase/'index.json'
if index.is_file():
 for item in json.loads(index.read_text()):
  row=item['row'];r['completed'].append({key:row[key] for key in ['backend','repeat','bs_label','slowest_rank']})
files=list(phase.glob('*.log'))+list(phase.glob('*/*/clock-calibration/*.log'))+list(phase.glob('*/*/rank*.log'))
for path in files:
 if not path.is_file():continue
 with path.open('rb') as f:
  f.seek(max(0,path.stat().st_size-2200));lines=f.read().decode('utf-8','replace').splitlines()
 r['files'].append({'path':str(path),'bytes':path.stat().st_size,'tail':[x[:350] for x in lines[-4:]]})
r['files']=r['files'][-35:]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode('utf-8','replace')
  if str(root) in cmd and any(x in cmd for x in ['ubx_ep16_first_hop','ubx_clock_calibrate','run_ep16_sixpeer.py','remote_phase.py']):r['active'].append({'pid':int(proc.name),'program':cmd.split()[0]})
 except OSError:pass
print(json.dumps(r))
'''
p=subprocess.run([*find_ssh('90.90.93.188'),'python3 -'],input=remote,text=True,capture_output=True,timeout=50);assert p.returncode==0
result=json.loads(p.stdout)
error=Path('sixpeer188-a-4096-r2.stderr')
if error.is_file():result['saved_remote_error']=error.read_text(errors='replace').splitlines()[-8:]
probe=Path(__file__).with_name('health.py').read_text()+'\nprint(json.dumps(check_cards_idle()))\n'
def status(host):
 p=subprocess.run([*find_ssh(host),'python3 -'],input=probe,text=True,capture_output=True,timeout=60)
 return {'host':host,'occupancy':json.loads(p.stdout)} if p.returncode==0 else {'host':host,'state':'indeterminate'}
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:result['hosts']=list(pool.map(status,['90.90.93.79','90.90.93.81','90.90.93.188']))
print(json.dumps(result))
