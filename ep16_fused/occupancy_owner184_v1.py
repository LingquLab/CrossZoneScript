"""Identify live collective occupants and their ancestors without signals or device launch."""
import pathlib,subprocess
from transport import find_ssh
remote=pathlib.Path(__file__).with_name('p0_occupancy_helpers.py').read_text()+r'''
import json
r={'read_only':True,'device_launch':False,'samples':[],'ancestors':[]}
tracked=set([1704307,1642501,252397]); identities={}
for sample in range(3):
 with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
  devices=list(pool.map(query,range(16)))
 rows=snapshot()
 r['samples'].append({'time':time.time(),'devices':devices})
 for device in devices:tracked.update(device.get('pids',[]))
 tracked.update(pid for pid,row in rows.items() if row['comm'] in ['scatter_test','all_reduce_test'])
 for leaf in list(tracked):
  pid=leaf
  for _ in range(5):
   row=rows.get(pid)
   if not row:break
   key=(pid,row['start'])
   if key not in identities:
    item=dict(row)
    try:
     p=pathlib.Path('/proc')/str(pid)
     item['scripts']=[pathlib.Path(x.decode(errors='replace')).name for x in (p/'cmdline').read_bytes().split(b'\0') if x.endswith(b'.py')]
     item['cwd']=str((p/'cwd').resolve())
    except OSError:pass
    identities[key]=item
   pid=row['ppid']
 if sample<2:time.sleep(5)
r['ancestors']=list(identities.values())[:60]
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=remote,text=True,capture_output=True,timeout=90)
if p.returncode:raise RuntimeError('Occupancy owner audit failed: '+p.stderr[-300:])
print(p.stdout.strip())
