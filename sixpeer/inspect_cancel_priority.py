"""Establish remote effects after cancellation before any replacement workload."""
import concurrent.futures,json,subprocess
from pathlib import Path
from transport import find_ssh
health=Path(__file__).with_name('health.py').read_text()
remote=r'''
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
phase=root/PHASE
records=json.loads((phase/'index.json').read_text()) if (phase/'index.json').exists() else []
keys=['peers','backend','repeat','token_bytes','tokens_per_peer','bs_label','slowest_rank','bytes_per_rank']
result={'phase':PHASE,'completed':[{key:item['row'][key] for key in keys} for item in records],'receipt_exists':(phase/'receipt.json').exists(),'occupancy':check_cards_idle(),'active':[]}
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:args=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
 except OSError:continue
 if str(root) in args and any(name in args for name in ['remote_priority_first.py','remote_modes_phase.py','run_ep16_sixpeer.py','ubx_clock_calibrate','ubx_ep16_first_hop']):
  result['active'].append({'pid':int(proc.name),'command':args[:1000]})
result['active']=result['active'][:24]
print(json.dumps(result))
'''
def probe(pair):
 host,phase=pair
 code=health+'\nPHASE='+repr(phase)+'\n'+remote
 p=subprocess.run([*find_ssh(host),'python3 -'],input=code,text=True,capture_output=True,timeout=120)
 assert p.returncode==0,'Read-only cancellation inspection failed'
 return {'host':host,**json.loads(p.stdout)}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 results=list(pool.map(probe,[('90.90.93.79','priority-7k16k-firstpass'),('90.90.93.188','formal-modes-pair_fold-8192')]))
print(json.dumps(results))
