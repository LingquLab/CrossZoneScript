"""Read the two requested PODs without launching jobs or changing containers."""
import base64
import json
from pathlib import Path
import sys

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump

node64=base64.b64encode((folder.parent/'ep_transport_direction/scan_available_node.py').read_bytes()).decode()
remote='''import concurrent.futures,json,shlex,subprocess
from datetime import datetime,timezone
node64=NODE64
targets=[(suffix,2222 if suffix==53 else 22) for suffix in [53,54,55,56,65,66,67,68]]
def read(target):
 suffix,port=target
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','-o','ConnectionAttempts=1',
  '-p',str(port),'root@7.248.102.'+str(suffix),'python3 -c '+shlex.quote(code)+' '+str(suffix)],
  capture_output=True,text=True,timeout=155)
 if p.returncode:
  return dict(host='7.248.102.'+str(suffix),port=port,pod='pod1' if suffix<60 else 'pod2',
   ssh_accessible=p.returncode!=255,read_exit=p.returncode)
 row=json.loads(p.stdout)
 assert len(row['devices'])==8 and len({d['device'] for d in row['devices']})==8
 row.update(port=port,pod='pod1' if suffix<60 else 'pod2',ssh_accessible=True)
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(read,targets))
pods=[]
for name in ['pod1','pod2']:
 hosts=[r for r in rows if r['pod']==name]
 idle=[r for r in hosts if r.get('occupancy')=='idle']
 prepared=[r for r in idle if any(c.get('probe_exit')==0 and c.get('sdk_env') and
  len(c.get('device_nodes',[]))==8 for c in r.get('test_containers',[]))]
 ordered=sorted(idle,key=lambda r:(r not in prepared,r['host']))
 pods.append(dict(pod=name,hosts=len(hosts),idle_hosts=[r['host'] for r in idle],
  idle_devices=sum(d['state']=='idle' for r in hosts for d in r.get('devices',[])),
  busy_devices=sum(d['state']=='busy' for r in hosts for d in r.get('devices',[])),
  unknown_devices=sum(d['state']=='unknown' for r in hosts for d in r.get('devices',[])),
  query_failures=sum('occupancy' not in r for r in hosts),
  idle_with_test_container=[r['host'] for r in prepared],
  candidate_16p_pair=[r['host'] for r in ordered[:2]] if len(ordered)>=2 else [],
  candidate_32p_hosts=[r['host'] for r in ordered] if len(ordered)==4 else []))
print(json.dumps(dict(checked_at=datetime.now(timezone.utc).isoformat(),read_only=True,
 npu_started=False,benchmark_started=False,pods=pods,hosts=rows)))
'''.replace('NODE64',repr(node64))
compile(remote,'alternate_pods_read_only','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=190))
assert len(record['hosts'])==8 and all(r['host'] in {'7.248.102.'+str(i) for i in [53,54,55,56,65,66,67,68]} for r in record['hosts'])
destination=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
destination.mkdir(parents=True,exist_ok=True)
from datetime import datetime,timezone
path=destination/('alternate-pods-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'.json')
path.write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(path)
print(json.dumps(record))
if any('occupancy' not in r for r in record['hosts']):raise SystemExit(1)
