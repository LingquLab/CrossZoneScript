import json,subprocess
from pathlib import Path
from transport import find_ssh
remote=r'''
import json,pathlib,re,subprocess
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
files=[root/'normalize-rootinfo.log'] + list(root.glob('smoke2-*.log'))
files+=list(root.glob('smoke2-*/repeat*/rank*.log'))
files+=list(root.glob('smoke2-*/repeat*/clock-calibration/local0.log'))
out={'logs':[],'owned_processes':[]}
for path in files:
 if not path.is_file():continue
 with path.open('rb') as f:
  f.seek(max(0,path.stat().st_size-6000));lines=f.read().decode('utf-8','replace').splitlines()
 selected=[line for line in lines if any(key in line.lower() for key in ['error','fail','assert','traceback','exception','timeout'])][-6:]
 out['logs'].append({'path':str(path),'bytes':path.stat().st_size,'errors':[x[:350] for x in selected[-3:]]})
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:
  cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode('utf-8','replace')
  if str(root) in cmd and ('ubx_ep16_first_hop' in cmd or 'ubx_clock_calibrate' in cmd or 'run_ep16_sixpeer.py' in cmd):out['owned_processes'].append({'pid':int(proc.name),'program':cmd.split()[0]})
 except OSError:pass
out['receipts']=[p.name for p in root.glob('*.receipt.json')]
out['rootinfo_exists']=(root/'rootinfo-compatible.json').is_file()
out['summaries']=[str(p) for p in root.glob('smoke2-*/summary.json')]
import sys
sys.path.insert(0,str(root/'scripts-smoke3'))
from health import check_cards_idle
out['occupancy']=check_cards_idle()
print(json.dumps(out))
'''
p=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=remote,text=True,capture_output=True,timeout=45)
assert p.returncode==0,'Read-only inspection failed'
result=json.loads(p.stdout)
error=Path('sixpeer-smoke3.stderr')
if error.is_file():result['saved_remote_error']=error.read_text(errors='replace').splitlines()[-8:]
print(json.dumps(result))
