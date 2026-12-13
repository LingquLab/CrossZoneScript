"""Read existing resource coordinator schema/lease-state fields; never write its DB."""
from concurrent.futures import ThreadPoolExecutor
import json
from transport import HOSTS,rpc
PROBE=r'''import importlib.util,json,pathlib,sqlite3,subprocess
path=pathlib.Path('/tmp/mindie-npu-coordinator/v1/coordinator.sqlite3');r=dict(exists=path.is_file(),read_only=True)
if path.is_file():
 db=sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True,timeout=3)
 tables=[v[0] for v in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
 r['tables']=[]
 for table in tables[:12]:
  quoted='"'+table.replace('"','""')+'"';columns=[v[1] for v in db.execute('PRAGMA table_info('+quoted+')')]
  selected=[c for c in columns if c in {'pid','owner_pid','status','state','device_id','npu_id','chip_id','expires_at','expires_at_ns','expires_at_epoch','lease_expires_at','released_at','heartbeat_at','claimed_at','lease_until'}]
  record=dict(name=table,columns=columns,row_count=db.execute('SELECT COUNT(*) FROM '+quoted).fetchone()[0])
  if selected:
   query='SELECT '+','.join('"'+c+'"' for c in selected)+' FROM '+quoted+' LIMIT 16'
   record['state_rows']=[dict(zip(selected,row)) for row in db.execute(query)]
  r['tables'].append(record)
 db.close()
r['installed_commands']=[str(p) for base in ['/usr/local/bin','/usr/local/sbin','/usr/bin'] for p in pathlib.Path(base).glob('*') if any(k in p.name.lower() for k in ['npu','coordinator'])][:30]
for name in ['mindie_npu_coordinator','npu_coordinator']:
 try:spec=importlib.util.find_spec(name);r[name]=spec.origin if spec else None
 except (ImportError,ValueError):r[name]=None
print(json.dumps(r))
'''

def main():
 def one(host):
  try:return dict(host=host,coordinator=rpc(host,PROBE,20))
  except Exception as e:return dict(host=host,error=str(e)[-500:])
 with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,HOSTS))
 print(json.dumps(dict(stage='podc_existing_resource_coordinator_readonly',nodes=rows,npu_operator_launched=False)))

if __name__=='__main__':main()
