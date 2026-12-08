import json,subprocess
from transport import find_ssh
remote=r'''
import collections,hashlib,json,pathlib

def objects(value,key):
 if isinstance(value,dict):
  if key in value:yield value
  for child in value.values():yield from objects(child,key)
 elif isinstance(value,list):
  for child in value:yield from objects(child,key)

out=[]
for name in PATHS:
 path=pathlib.Path(name)
 if not path.is_file():continue
 data=json.loads(path.read_text());ranks=list(objects(data,'device_id'));rows=[]
 for rank in ranks:
  entries=list(objects(rank,'addr'));ports=[p for e in entries for p in e.get('ports',[])];counts=collections.Counter(ports)
  row={'device_id':rank['device_id'],'eid_count':len(entries),'duplicate_ports':{p:c for p,c in counts.items() if c>1},'empty_ports':sum(not p for p in ports)}
  if int(rank['device_id'])==0:
   row['entries']=[{'index':i,'ports':e.get('ports'),'keys':sorted(e),'eid_hash':hashlib.sha256(e['addr'].encode()).hexdigest()[:16]} for i,e in enumerate(entries)]
  rows.append(row)
 out.append({'path':name,'ranks':rows})
root=pathlib.Path('/root/ubx-sixpeer-e5c3f2fc')
summary=root/'smoke-mem-4096/summary.json'
if summary.is_file():
 row=json.loads(summary.read_text())[0]
 out.append({'mem_smoke':{key:row[key] for key in ['passed','backend','bytes_per_rank','slowest_rank','start_skew_us']}})
print(json.dumps(out))
'''
all_results=[]
for host,paths in [('90.90.93.79',['/root/ubx-sixpeer-e5c3f2fc/rootinfo-current.json','/etc/hccl_rootinfo.json.before_qmma_fix.20261207-195019']),('90.90.93.188',['/root/ubx-urma-bandwidth-397a33d9c9fe/hccl_rootinfo.json'])]:
 p=subprocess.run([*find_ssh(host),'python3 -'],input='PATHS='+repr(paths)+'\n'+remote,text=True,capture_output=True,timeout=40)
 assert p.returncode==0,'Read-only RootInfo inspection failed'
 all_results.append({'host':host,'result':json.loads(p.stdout)})
print(json.dumps(all_results))
