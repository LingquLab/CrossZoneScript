"""Terminate only the user-cancelled remote batch, preserving saved results."""
import json,subprocess
from pathlib import Path
from transport import find_ssh
remote=r'''
import json,os,pathlib,signal,time
root='/root/ubx-sixpeer-e5c3f2fc'
controller=root+'/scripts-priority-7k16k-firstpass/remote_priority_first.py'
phase=root+'/priority-7k16k-firstpass'
def argv(pid):
 try:return (pathlib.Path('/proc')/str(pid)/'cmdline').read_bytes().decode(errors='replace').split('\0')
 except OSError:return []
def scan():
 return [(int(p.name),argv(int(p.name))) for p in pathlib.Path('/proc').iterdir() if p.name.isdigit()]
controllers=[pid for pid,args in scan() if controller in args]
for pid in controllers:
 if controller in argv(pid):os.kill(pid,signal.SIGSTOP)
# Each case is launched with start_new_session=True. Its calibration workers inherit that group.
leaders=[]
for pid,args in scan():
 if '--output' not in args:continue
 destination=args[args.index('--output')+1]
 if destination.startswith(phase+'/') and any(a.endswith('/run_ep16_sixpeer.py') for a in args):
  assert os.getpgid(pid)==pid,'Unexpected task process group; do not signal unrelated group'
  leaders.append(pid);os.killpg(pid,signal.SIGTERM)
for pid in controllers:
 if controller in argv(pid):
  os.kill(pid,signal.SIGTERM);os.kill(pid,signal.SIGCONT)
deadline=time.monotonic()+15
while time.monotonic()<deadline:
 active=[(pid,args) for pid,args in scan() if controller in args or any(a.startswith(phase+'/') for a in args)]
 if not active:break
 time.sleep(0.5)
# Only signal remaining processes whose current arguments still bind to the cancelled phase.
for pid,args in active:
 current=argv(pid)
 if controller in current or any(a.startswith(phase+'/') for a in current):os.kill(pid,signal.SIGKILL)
time.sleep(1)
remaining=[pid for pid,args in scan() if controller in args or any(a.startswith(phase+'/') for a in args)]
assert not remaining,'Cancelled task still has processes'
completed=[]
for path in pathlib.Path(phase).glob('*/summary.json'):
 for row in json.loads(path.read_text()):
  if row.get('passed'):completed.append({key:row[key] for key in ['backend','token_bytes','tokens_per_peer','slowest_rank']})
print(json.dumps({'cancelled_controllers':controllers,'cancelled_case_groups':leaders,'remaining_owned_processes':remaining,'preserved_completed':completed,'other_hosts_untouched':True}))
'''
p=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=remote,text=True,capture_output=True,timeout=60)
Path('stop-priority.stdout').write_text(p.stdout);Path('stop-priority.stderr').write_text(p.stderr)
assert p.returncode==0,'Scoped cancellation failed; inspect saved evidence'
print(json.dumps(json.loads(p.stdout)))
