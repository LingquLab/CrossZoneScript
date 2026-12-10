"""Read the saved build failure and current device occupants; no mutation or launch."""
import pathlib, subprocess
from transport import find_ssh
remote = pathlib.Path(__file__).with_name('p0_occupancy_helpers.py').read_text() + r'''
import json
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/p1-queue-probe-v1')
p=root/'build-receipt.json'
r={'read_only':True,'device_launch':False,'receipt_exists':p.exists()}
if p.exists():
 r['build']=json.loads(p.read_text())
r['logs']={}
for name in ['device.log','link.log','host.log']:
 p=root/'build'/name
 if p.exists():
  data=p.read_text(errors='replace')
  r['logs'][name]={'bytes':len(data.encode()),'tail':data[-2200:]}
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
 devices=list(pool.map(query,range(16)))
r['devices']=devices
rows=snapshot(); entries={}
for d in devices:
 for pid in d.get('pids',[]):
  for level in range(4):
   row=rows.get(pid)
   if not row:break
   if pid not in entries:
    item=dict(row)
    try:
     argv=(pathlib.Path('/proc')/str(pid)/'cmdline').read_bytes().split(b'\0')
     item['scripts']=[pathlib.Path(a.decode(errors='replace')).name for a in argv if a.endswith(b'.py')]
    except OSError:pass
    entries[pid]=item
   pid=row['ppid']
r['occupant_ancestors']=list(entries.values())[:50]
print(json.dumps(r,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=remote,text=True,capture_output=True,timeout=75)
if p.returncode:raise RuntimeError('Read-only audit failed: '+p.stderr[-400:])
print(p.stdout.strip())
