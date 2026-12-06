"""User-authorized selected-host NPU occupancy cleanup immediately before our test."""
import json,os,re,signal,subprocess,time
from pathlib import Path
from health import check_cards_idle

def identity(pid):
 p=Path('/proc')/str(pid)
 try:
  f=(p/'stat').read_text().rsplit(')',1)[1].split()
  return ((p/'comm').read_text().strip(),f[19],f[0])
 except FileNotFoundError:return None

# Scope is the explicitly selected test host's16 devices, never a process-name kill.
targets=set()
for device in range(16):
 p=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=4)
 assert p.returncode==0,'NPU occupancy query failed'
 pids={int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)}
 assert pids or 'no process in device' in p.stdout.lower(),'Unrecognized occupancy format'
 targets.update(pids)
original={pid:v for pid in targets if (v:=identity(pid)) is not None}
parents={}
for pid in original:
 ancestor=pid
 for _ in range(3):
  try:
   path=Path('/proc')/str(ancestor);f=(path/'stat').read_text().rsplit(')',1)[1].split()
   args=(path/'cmdline').read_bytes().split(b'\0')
   script=''
   if len(args)>1 and args[1].endswith((b'.py',b'.sh')):script=args[1].decode(errors='replace')[-180:]
   parents[str(ancestor)]=dict(comm=(path/'comm').read_text().strip(),ppid=int(f[1]),pgid=int(f[2]),script=script)
   ancestor=int(f[1])
   if ancestor<=1:break
  except FileNotFoundError:break
for pid,v in original.items():
 now=identity(pid)
 if now is not None and now[:2]==v[:2]:
  try:os.kill(pid,signal.SIGTERM)
  except ProcessLookupError:pass
for _ in range(60):
 if all((v:=identity(pid)) is None or v[2]=='Z' for pid in original):break
 time.sleep(.1)
forced=[]
for pid,v in original.items():
 now=identity(pid)
 if now is not None and now[:2]==v[:2] and now[2]!='Z':
  os.kill(pid,signal.SIGKILL);forced.append(pid)
time.sleep(1)
post=check_cards_idle()
result=dict(targeted=sorted(targets),processes={str(p):v[0] for p,v in original.items()},parents=parents,sigkill=forced,post=post)
print(json.dumps(result,separators=(',',':')))
raise SystemExit(0 if post['idle16'] else 1)
