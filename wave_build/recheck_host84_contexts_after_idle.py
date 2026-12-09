"""User-requested one-time context recheck; rule out prior probe processes."""
import ast,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
PRE=r'''
import json
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-host84-context-probe-recheck-v1')
p=json.loads((root/'receipt.json').read_text());assert p['status']=='WAITING_FOR_IDLE' and not p.get('device_launch')
active=[]
for entry in Path('/proc').iterdir():
 if not entry.name.isdigit():continue
 try:
  command=(entry/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  cwd=(entry/'cwd').resolve()
 except OSError:continue
 if cwd==root and ('torch.npu.set_device(' in command or 'npu.synchronize()' in command):active.append(int(entry.name))
assert not active,'Previous context probe processes remain; do not replay'
print(json.dumps(dict(status='PREVIOUS_PROBE_EXITED')))
'''
q=subprocess.run([*ssh,'python3 -'],input=PRE,capture_output=True,text=True,timeout=60)
Path('context-recheck2-preflight.stdout.log').write_text(q.stdout);Path('context-recheck2-preflight.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Recheck preflight stopped; inspect saved logs'
tree=ast.parse((HERE/'probe_host84_device_contexts.py').read_text())
code=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='CODE' for t in n.targets))
code=code.replace('ep16-host84-context-probe-v1','ep16-host84-context-probe-recheck-v2')
compile(code,'context-recheck','exec')
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+code,capture_output=True,text=True,timeout=250)
Path('context-recheck2.stdout.log').write_text(q.stdout);Path('context-recheck2.stderr.log').write_text(q.stderr)
if q.returncode:
 try:
  d=json.loads(q.stdout);detail=dict(status=d.get('status'),device_launch=d.get('device_launch'),busy_or_unknown=d.get('busy_or_unknown'),passed_devices=[x['device'] for x in d.get('checks',[]) if x['status']=='PASS'],failed_checks=[x for x in d.get('checks',[]) if x['status']!='PASS'])
 except ValueError:detail=dict(status='READ_SAVED_RECHECK_LOGS')
 raise AssertionError('Context recheck stopped: '+json.dumps(detail,separators=(',',':'))[:2200])
assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
