"""Locate large filesystem directories and Docker logs on .58, metadata only."""
import json
from pathlib import Path
import sys
sys.path.append(str(Path(__file__).parent.parent/'podc_dataflag_compare'))
from transport import jump

HOST = r'''import concurrent.futures,json,os,pathlib,subprocess
def measure(path):
 try:
  p=subprocess.run(['du','-x','-B1','--max-depth=1',path],capture_output=True,text=True,timeout=85)
  raw=p.stdout;status=p.returncode;partial=False
 except subprocess.TimeoutExpired as exc:raw=(exc.stdout or b'').decode(errors='replace');status=None;partial=True
 rows=[]
 for line in raw.splitlines():
  size,sep,name=line.partition('\t')
  if sep and size.isdecimal():rows.append(dict(path=name,allocated_bytes=int(size)))
 return dict(root=path,exit_code=status,partial=partial,directories=sorted(rows,key=lambda r:r['allocated_bytes'],reverse=True)[:16])
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(measure,['/var','/home','/tmp','/root','/opt']))
out=dict(host='7.248.102.58',read_only=True,files_deleted=0,directory_usage=rows)
p=subprocess.run(['docker','system','df','--format','{{json .}}'],capture_output=True,text=True,timeout=55)
out['docker_summary']=[json.loads(line) for line in p.stdout.splitlines() if line.startswith('{')]
p=subprocess.run(['docker','ps','-aq'],capture_output=True,text=True,timeout=15)
ids=p.stdout.split();logs=[]
if ids:
 p=subprocess.run(['docker','inspect',*ids[:40]],capture_output=True,text=True,timeout=25)
 assert p.returncode==0
 for item in json.loads(p.stdout):
  path=item.get('LogPath');s=pathlib.Path(path).stat() if path and pathlib.Path(path).is_file() else None
  logs.append(dict(name=item['Name'],running=item['State']['Running'],log_path=path,log_bytes=s.st_size if s else 0,log_allocated_bytes=s.st_blocks*512 if s else 0,upper_dir=item.get('GraphDriver',{}).get('Data',{}).get('UpperDir')))
out['container_log_sizes']=sorted(logs,key=lambda r:r['log_allocated_bytes'],reverse=True)
print(json.dumps(out))
'''

if __name__ == '__main__':
    source = '''import json,subprocess
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.58','python3 -B -'],input=HOST_VALUE,capture_output=True,text=True,timeout=280)
assert p.returncode==0,p.stderr[-1200:]
print(json.dumps(json.loads(p.stdout)))
'''.replace('HOST_VALUE',repr(HOST))
    out=jump(source,295)
    payload=json.dumps(out);assert len(payload.encode())<50000
    print(payload)
