"""Check occupancy every minute for up to one hour, then probe contexts once."""
import ast,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
source=(HERE/'probe_host84_device_contexts.py').read_text()
tree=ast.parse(source)
code=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='CODE' for t in n.targets))
code=code.replace('ep16-host84-context-probe-v1','ep16-host84-context-probe-minute-v1')
a=code.index('for i in range(2):');b=code.index("build=Path(",a)
code=code[:a]+'''deadline=time.monotonic()+3600
r.update(interval_seconds=60,occupancy_checks=0);save()
while True:
 q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'90.90.93.84','ssh':'local'}]}),capture_output=True,text=True,timeout=45)
 assert q.returncode in (0,1,3);d=json.loads(q.stdout)['environments'][0]
 r['occupancy_checks']+=1;r['busy_or_unknown']=[x['id'] for x in d['devices'] if x['state']!='idle'];r['status']='WAITING_FOR_IDLE';save()
 if d['status']=='idle':
  time.sleep(5)
  q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'90.90.93.84','ssh':'local'}]}),capture_output=True,text=True,timeout=45)
  assert q.returncode in (0,1,3);confirm=json.loads(q.stdout)['environments'][0]
  if confirm['status']=='idle':break
 if time.monotonic()>=deadline:
  save();print(json.dumps(r));raise SystemExit(1)
 time.sleep(min(60,max(0,deadline-time.monotonic())))
''' +code[b:]
compile(code,'minute-monitor','exec')
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+code,capture_output=True,text=True,timeout=3900)
Path('minute-context.stdout.log').write_text(q.stdout);Path('minute-context.stderr.log').write_text(q.stderr)
assert len(q.stdout.encode())<=4096
if q.stdout.strip():print(q.stdout.strip())
raise SystemExit(q.returncode)
