"""One-shot occupancy and names of occupying tasks; never launch or signal jobs."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CHECKER=(HERE/'check_npu_status.py').read_text()
REMOTE=r'''
import datetime,json,re,subprocess
from pathlib import Path
inventory={'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':HOST,'ssh':'local'}]}
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3),'Occupancy checker failed'
report=json.loads(q.stdout)
target=report['environments'][0] if 'environments' in report else report['targets'][0]
busy=[d['id'] for d in target['devices'] if d['state']=='busy']
card_pids={};pids=set()
for device in busy:
 q=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=10)
 if q.returncode!=0:card_pids[str(device)]=None;continue
 values=[int(n) for n in re.findall(r'Process id\s*:\s*(\d+)',q.stdout,re.I)]
 card_pids[str(device)]=values;pids.update(values)
processes=[]
for pid in sorted(pids):
 for depth in range(3):
  if any(x['pid']==pid for x in processes):break
  p=Path('/proc')/str(pid)
  try:
   fields=(p/'stat').read_text().rsplit(')',1)[1].split()
   comm=(p/'comm').read_text().strip()
   args=(p/'cmdline').read_bytes().split(b'\0')
   scripts=[]
   for arg in args:
    text=arg.decode(errors='replace')
    if text.endswith(('.py','.sh')):scripts.append(Path(text).name[:120])
   age=subprocess.run(['ps','-p',str(pid),'-o','etimes='],capture_output=True,text=True,timeout=5).stdout.strip()
   processes.append(dict(pid=pid,ppid=int(fields[1]),state=fields[0],name=comm[:100],scripts=scripts[:3],elapsed_s=int(age) if age.isdigit() else None,ancestor_depth=depth))
   pid=int(fields[1])
   if pid<2:break
  except (OSError,ValueError):break
print(json.dumps(dict(host=HOST,checked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),read_only=True,device_launch=False,signals_sent=False,status=target['status'],devices=target['devices'],card_pids=card_pids,processes=processes[:40]),separators=(',',':')))
'''
def inspect(host):
 code='HOST='+repr(host)+'\nCHECKER='+repr(CHECKER)+'\n'+REMOTE
 q=subprocess.run([*find_ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=260)
 Path('current-'+host.rsplit('.',1)[1]+'.stdout.log').write_text(q.stdout)
 Path('current-'+host.rsplit('.',1)[1]+'.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Current occupancy query failed'
 return json.loads(q.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
 rows=list(pool.map(inspect,['90.90.93.79','90.90.93.81','90.90.93.188']))
text=json.dumps(dict(read_only=True,device_launch=False,signals_sent=False,environments=rows),separators=(',',':'));assert len(text.encode())<22000
print(text)
