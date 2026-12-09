"""Terminate only freshly identified occupiers of the authorized test devices, then reprobe."""
import concurrent.futures,json,os,re,signal,subprocess,sys,time
from pathlib import Path
devices=json.loads(sys.argv[1])
def probe(device):
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=10)
  valid=p.returncode==0 and re.search(r'NPU ID\s*:\s*'+str(device)+r'\b',p.stdout)
  processes=[{'pid':int(pid),'name':name} for pid,name in re.findall(r'Process id\s*:\s*(\d+)\s+Process name:\s*(\S+)',p.stdout)]
  state='busy' if valid and processes else 'idle' if valid and 'No process in device.' in p.stdout else 'unknown'
  return {'device':device,'state':state,'processes':processes}
 except subprocess.TimeoutExpired:
  return {'device':device,'state':'unknown','processes':[]}
def snapshot():
 with concurrent.futures.ThreadPoolExecutor(max_workers=len(devices)) as pool:
  return list(pool.map(probe,devices))
def identity(pid):
 try:
  fields=(Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()
  if fields[0] in ('Z','X'): return None
  return (fields[19],os.readlink('/proc/'+str(pid)+'/exe'))
 except (OSError,IndexError): return None
def send(pid,expected,fd,sig):
 if identity(pid)!=expected: return False
 try:
  if fd is not None: signal.pidfd_send_signal(fd,sig,None,0)
  else: os.kill(pid,sig)
  return True
 except ProcessLookupError: return False
result={'before':snapshot(),'terminated':[],'forced':[],'passes':0}
current=result['before']
for attempt in range(2):
 if any(row['state']=='unknown' for row in current): break
 if all(row['state']=='idle' for row in current): break
 result['passes']+=1
 targets={process['pid']:process['name'] for row in current for process in row['processes']}
 selected=[]
 try:
  for pid,name in targets.items():
   expected=identity(pid)
   if expected is None: continue
   fd=None
   try:
    if hasattr(os,'pidfd_open') and hasattr(signal,'pidfd_send_signal'): fd=os.pidfd_open(pid,0)
   except ProcessLookupError: continue
   selected.append((pid,expected,fd))
   if send(pid,expected,fd,signal.SIGTERM): result['terminated'].append(pid)
  deadline=time.monotonic()+6
  while time.monotonic()<deadline and any(identity(pid)==expected for pid,expected,fd in selected):
   time.sleep(.2)
  for pid,expected,fd in selected:
   if identity(pid)==expected and send(pid,expected,fd,signal.SIGKILL): result['forced'].append(pid)
 finally:
  for pid,expected,fd in selected:
   if fd is not None: os.close(fd)
 time.sleep(1)
 current=snapshot()
result['after']=current
result['idle']=all(row['state']=='idle' for row in current)
print(json.dumps(result,separators=(',',':')))
raise SystemExit(0 if result['idle'] else 1)
