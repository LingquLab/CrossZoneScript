"""Read the P1 monitor and saved/live receipts without restarting any work."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
session=next(p for p in HERE.parents if p.name=='b563aca5-0ce4-4be7-b332-a335815c49c0')
root=session/'monitoring/ep16-wave-p1-5137dd7'
p=root/'state.json'
report=dict(read_only=True,device_launch=False,monitor_exists=p.is_file())
if p.is_file():
 state=json.loads(p.read_text());report['monitor']=state
 host=state.get('preparing_host')
 if host:
  saved=root/('prepare-'+host.rsplit('.',1)[1]+'.stdout.log')
  if saved.is_file() and saved.read_text().strip():report['saved_prepare']=json.loads(saved.read_text())
 if state.get('benchmark_root'):
  host=state['selected_host'];assert host in ['90.90.93.79','90.90.93.81','90.90.93.188']
  find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
  code='ROOT='+repr(state['benchmark_root'])+'\n'+r'''
import json
from pathlib import Path
p=Path(ROOT)/'benchmark-receipt.json'
report=dict(receipt_exists=p.is_file())
if p.is_file():
 state=json.loads(p.read_text())
 for value in state.get('correctness',{}).values():value.pop('model_errors',None)
 active=state.get('active')
 if active and isinstance(active.get('pid'),int):active['process_exists']=(Path('/proc')/str(active['pid'])).exists()
 report['benchmark']=state
print(json.dumps(report,separators=(',',':')))
'''
  q=subprocess.run([*find_ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=90)
  assert q.returncode==0,'Live receipt read failed; no test replayed'
  report['live']=json.loads(q.stdout)
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<60000
print(text)
