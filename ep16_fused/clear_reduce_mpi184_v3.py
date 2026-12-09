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
# Stop a dedicated MPI launcher only when its entire live descendant tree
# contains the verified reduce workload and its Hydra proxy.
proc_rows={}
for proc in pathlib.Path('/proc').iterdir():
 if proc.name.isdigit():
  row=identity(int(proc.name))
  if row:proc_rows[row['pid']]=row
launchers=[]
for row in list(targets.values()):
 proxy=proc_rows.get(row['ppid'])
 launcher=proc_rows.get(proxy['ppid']) if proxy and proxy['comm']=='hydra_pmi_proxy' else None
 if not launcher or launcher['comm'] not in ('mpirun','mpiexec.hydra'):continue
 descendants=set();pending=[launcher['pid']]
 while pending:
  parent=pending.pop()
  children=[p for p,r in proc_rows.items() if r['ppid']==parent and p not in descendants]
  descendants.update(children);pending.extend(children)
 if not descendants or not all(proc_rows[p]['comm'] in ('reduce_test','hydra_pmi_proxy') for p in descendants):continue
 if not any(proc_rows[p]['comm']=='reduce_test' for p in descendants):continue
 launchers.append(launcher['pid'])
 targets[launcher['pid']]=launcher
 for pid in descendants:targets[pid]=proc_rows[pid]
signals=[]
for sig in [signal.SIGTERM,signal.SIGKILL]:
 if sig==signal.SIGKILL:time.sleep(12)
 for pid,row in sorted(targets.items()):
  now=identity(pid)
  if not now or now['start']!=row['start'] or now['comm']!=row['comm']:continue
  try:os.kill(pid,sig);signals.append({'pid':pid,'signal':sig.name})
  except ProcessLookupError:pass
 if sig==signal.SIGTERM and not any(identity(pid) and identity(pid)['start']==row['start'] for pid,row in targets.items()):break
time.sleep(3)
after=occupancy()
result={'host':'90.90.93.184','before':before,'ancestry':ancestry,'verified_targets':sorted(targets),'verified_mpi_launchers':sorted(set(launchers)),'signals':signals,
        'after':after,'status':'IDLE' if all(not row['pids'] and row['rc']==0 for row in after) else 'STILL_BUSY'}
receipt=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/fixed-graph-evidence-v5/receipt.json')
if receipt.exists():
 saved=json.loads(receipt.read_text())
 result['diagnostic_v5']={k:saved.get(k) for k in ('status','error','cases')}
print(json.dumps(result,separators=(',',':')))
'''


p = subprocess.run([*find_ssh('90.90.93.184'), 'python3 -'], input=REMOTE,
                   text=True, capture_output=True, timeout=220)
if p.returncode:
    raise RuntimeError('reduce_test cleanup failed: ' + p.stderr[-400:])
print(p.stdout.strip())
