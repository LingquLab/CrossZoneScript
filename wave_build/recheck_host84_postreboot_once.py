"""Check current occupancy and run one context probe only if all cards are idle."""
import ast,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
tree=ast.parse((HERE/'probe_host84_device_contexts.py').read_text())
code=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='CODE' for t in n.targets))
code=code.replace('ep16-host84-context-probe-v1','ep16-host84-context-probe-postreboot-v2')
code=code.replace("assert q.returncode in (0,1,3);d=json.loads(q.stdout)['environments'][0]", "assert q.returncode in (0,1,3);d=json.loads(q.stdout)['environments'][0]\n r['occupancy_status']=d['status'];r['device_states']=[{'device':x['id'],'state':x['state']} for x in d['devices']]\n r['boot_id']=Path('/proc/sys/kernel/random/boot_id').read_text().strip()")
code=code.replace("raise SystemExit(1)","raise SystemExit(0)")
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+code,capture_output=True,text=True,timeout=250)
Path('postreboot-recheck.stdout.log').write_text(q.stdout)
Path('postreboot-recheck.stderr.log').write_text(q.stderr)
try:d=json.loads(q.stdout)
except ValueError:raise AssertionError('No structured receipt; inspect saved logs without replay')
r={k:d.get(k) for k in ['host','status','boot_id','device_launch','occupancy_status','device_states','busy_or_unknown']}
r['passed_devices']=[x['device'] for x in d.get('checks',[]) if x['status']=='PASS']
r['failed_checks']=[x for x in d.get('checks',[]) if x['status']!='PASS']
s=json.dumps(r,separators=(',',':'));assert len(s.encode())<=4096
if q.returncode:raise AssertionError('Context check stopped: '+s)
print(s)
