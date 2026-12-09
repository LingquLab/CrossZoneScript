"""Stop only verified reduce_test processes using host184 NPUs."""
import json
import subprocess

from transport import find_ssh


REMOTE = r'''
import json,os,pathlib,re,signal,subprocess,time

def identity(pid):
 p=pathlib.Path(f'/proc/{pid}')
 try:
  stat=(p/'stat').read_text().split(') ',1)[1].split()
  return {'pid':pid,'comm':(p/'comm').read_text().strip(),'ppid':int(stat[1]),'start':stat[19]}
 except (FileNotFoundError,ProcessLookupError,ValueError,IndexError):return None

def occupancy():
 devices=[]
 for i in range(16):
  q=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=15)
  devices.append({'device':i,'rc':q.returncode,'pids':sorted({int(v) for v in re.findall(r'Process id\s*:\s*(\d+)',q.stdout)})})
 return devices

before=occupancy()
if any(row['rc'] for row in before):raise RuntimeError('Could not query all NPUs before cleanup')
gpu_pids={pid for row in before for pid in row['pids']}
targets={}
for pid in gpu_pids:
 row=identity(pid)
 if row and row['comm']=='reduce_test':targets[pid]=row
for row in list(targets.values()):
 parent=identity(row['ppid'])
 if parent and parent['comm']=='reduce_test':targets[parent['pid']]=parent
ancestry=[]
for target in list(targets.values()):
 pid=target['ppid']
 for depth in range(3):
  row=identity(pid)
  if not row or pid<2:break
  try:
   proc=pathlib.Path(f'/proc/{pid}')
   argv=(proc/'cmdline').read_bytes().split(b'\0')
   scripts=[pathlib.Path(v.decode(errors='replace')).name for v in argv if v.endswith((b'.py',b'.sh'))]
   ancestry.append({**row,'exe':str((proc/'exe').resolve()),'cwd':str((proc/'cwd').resolve()),'script_names':scripts})
  except OSError:pass
  pid=row['ppid']
signals=[]
for sig in [signal.SIGTERM,signal.SIGKILL]:
 if sig==signal.SIGKILL:time.sleep(12)
 for pid,row in sorted(targets.items()):
  now=identity(pid)
  if not now or now['start']!=row['start'] or now['comm']!='reduce_test':continue
  try:os.kill(pid,sig);signals.append({'pid':pid,'signal':sig.name})
  except ProcessLookupError:pass
 if sig==signal.SIGTERM and not any(identity(pid) and identity(pid)['start']==row['start'] for pid,row in targets.items()):break
time.sleep(3)
after=occupancy()
result={'host':'90.90.93.184','before':before,'ancestry':ancestry,'verified_targets':sorted(targets),'signals':signals,
        'after':after,'status':'IDLE' if all(not row['pids'] and row['rc']==0 for row in after) else 'STILL_BUSY'}
print(json.dumps(result,separators=(',',':')))
'''


p = subprocess.run([*find_ssh('90.90.93.184'), 'python3 -'], input=REMOTE,
                   text=True, capture_output=True, timeout=220)
if p.returncode:
    raise RuntimeError('reduce_test cleanup failed: ' + p.stderr[-400:])
print(p.stdout.strip())
