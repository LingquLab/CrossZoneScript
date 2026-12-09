"""Await changed boot ID, then one idle-admitted device context check."""
import ast,json,runpy,subprocess,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
ssh=None
old='65f55791-9a6e-4e07-8c26-f4228cdb768e';deadline=time.monotonic()+600;new=None;attempts=0
while time.monotonic()<deadline:
 attempts+=1
 try:
  if ssh is None:ssh=find_ssh('90.90.93.84')
  q=subprocess.run([*ssh,'cat /proc/sys/kernel/random/boot_id'],capture_output=True,text=True,timeout=20)
 except (subprocess.TimeoutExpired,RuntimeError):q=None
 if q is None or q.returncode!=0:ssh=None
 if q is not None and q.returncode==0:
  value=q.stdout.strip()
  if len(value)==36 and value!=old:new=value;break
 time.sleep(30)
assert new is not None,'No changed boot ID observed within the bounded reconnect window; do not reissue reboot'
Path('reboot-confirmation.json').write_text(json.dumps(dict(host='90.90.93.84',old_boot_id=old,new_boot_id=new,attempts=attempts)))
tree=ast.parse((HERE/'probe_host84_device_contexts.py').read_text())
code=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='CODE' for t in n.targets))
code=code.replace('ep16-host84-context-probe-v1','ep16-host84-context-probe-postreboot-v1')
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+code,capture_output=True,text=True,timeout=250)
Path('postreboot-context.stdout.log').write_text(q.stdout);Path('postreboot-context.stderr.log').write_text(q.stderr)
try:d=json.loads(q.stdout)
except ValueError:raise AssertionError('Reboot confirmed but context output unavailable; inspect saved logs without replay')
r=dict(host='90.90.93.84',reboot_confirmed=True,new_boot_id=new,status=d.get('status'),device_launch=d.get('device_launch'),busy_or_unknown=d.get('busy_or_unknown'),passed_devices=[x['device'] for x in d.get('checks',[]) if x['status']=='PASS'],failed_checks=[x for x in d.get('checks',[]) if x['status']!='PASS'])
s=json.dumps(r,separators=(',',':'));assert len(s.encode())<=4096
if q.returncode:raise AssertionError('Post-reboot check stopped: '+s[:2500])
print(s)
