"""Bounded read-only counter/tool capability inventory; no resets or traffic."""
from connection import *
from control_fanout import fanout
import base64
probe=r'''
from pathlib import Path
import shutil,subprocess,json
paths={name:shutil.which(name) for name in ['hccn_tool','urma_admin','ubctl','ethtool']}
for name in ['hccn_tool','urma_admin','ubctl']:
 if not paths[name]:
  found=[p for parent in ['/usr/local/Ascend/driver/tools','/usr/local/bin','/usr/bin'] if (p:=Path(parent)/name).is_file()]
  paths[name]=str(found[0]) if found else None
helps={}
for name in ['hccn_tool','urma_admin','ubctl']:
 if paths[name]:
  try:
   q=subprocess.run([paths[name],'-h'],capture_output=True,text=True,timeout=5)
   helps[name]=dict(code=q.returncode,text=(q.stdout+q.stderr)[:2400])
  except subprocess.TimeoutExpired:helps[name]=dict(timeout=True)
links=[]
for nic in Path('/sys/class/net').iterdir():
 if nic.name=='lo':continue
 stats={}
 for key in ['tx_bytes','rx_bytes','tx_packets','rx_packets','tx_errors','rx_errors','tx_dropped','rx_dropped']:
  try:stats[key]=int((nic/'statistics'/key).read_text())
  except (OSError,ValueError):pass
 try:speed=(nic/'speed').read_text().strip()
 except OSError:speed=None
 links.append(dict(name=nic.name,speed_Mbps_reported=speed,stats=stats))
ib=[]
for p in Path('/sys/class/infiniband').glob('*/ports/*/counters/port_*_data'):
 try:ib.append(dict(path=str(p),value=int(p.read_text())))
 except (OSError,ValueError):pass
print('__COUNTERS__'+json.dumps(dict(tools=paths,help=helps,links=links,ib_counters=ib)))
'''
rows=fanout(shlex.join(['python3','-c',probe]),timeout=25,label='counter-capabilities')
result=[]
for i,row in enumerate(rows):
 d=json.loads(base64.b64decode(row['stdout']).decode().rsplit('__COUNTERS__',1)[1]);d['node']=i;result.append(d)
(evidence/'counter-capabilities.json').write_text(json.dumps(result,indent=2))
print(json.dumps(dict(node0_help=result[0]['help'],nodes=[dict(node=d['node'],tools=d['tools'],interfaces=[dict(name=n['name'],speed_Mbps_reported=n['speed_Mbps_reported']) for n in d['links']],ib_counter_count=len(d['ib_counters'])) for d in result],scope='Read-only inventory and raw snapshots, not a backend traffic comparison; NPU-port mapping, byte units, background and protocol overhead not established.')))
