"""Read only device0 process metadata; do not export command lines or usernames."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
CODE=r'''
import datetime,json,os,re,subprocess
from pathlib import Path
q=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=15)
assert q.returncode==0,'Device0 process query failed'
pids=sorted(set(map(int,re.findall(r'Process id\s*:\s*(\d+)',q.stdout,re.I))))
boot=next(int(x.split()[1]) for x in Path('/proc/stat').read_text().splitlines() if x.startswith('btime '));hz=os.sysconf('SC_CLK_TCK')
rows=[]
for pid in pids[:12]:
 p=Path('/proc')/str(pid);row=dict(device_pid=pid,proc_visible=p.exists())
 try:
  row['name']=(p/'comm').read_text().strip()[:80]
  status=(p/'status').read_text().splitlines();row['ppid']=next(int(x.split()[1]) for x in status if x.startswith('PPid:'))
  stat=(p/'stat').read_text();fields=stat[stat.rfind(')')+2:].split();row['state']=fields[0];row['started_at_utc']=datetime.datetime.fromtimestamp(boot+int(fields[19])/hz,datetime.timezone.utc).isoformat()
  cwd=(p/'cwd').resolve();cmd=(p/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
  markers=['ep16-host84-context-probe','ep16-gate0-step1-host84','ep16-wave-p4a-780f97e-host84','ep16-p2p3-native-host84']
  matches=[x for x in markers if x in str(cwd) or x in cmd];row['our_task_matches']=matches
  row['known_test_entry']=next((x for x in ['test_combine.py','torch.distributed.run','torch.npu.set_device'] if x in cmd),None)
 except (OSError,ValueError,StopIteration):row['metadata_status']='UNAVAILABLE_OR_EXITED'
 rows.append(row)
r=dict(read_only=True,device_launch=False,host='90.90.93.84',device=0,process_count=len(pids),processes=rows)
s=json.dumps(r,separators=(',',':'));assert len(s.encode())<=4096;print(s)
'''
q=subprocess.run([*ssh,'python3 -'],input=CODE,capture_output=True,text=True,timeout=60)
Path('device0-process.stdout.log').write_text(q.stdout);Path('device0-process.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read-only process lookup failed';assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
