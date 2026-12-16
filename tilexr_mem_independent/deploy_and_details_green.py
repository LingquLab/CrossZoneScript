"""Deploy the successful build and inspect prerequisite evidence; start no NPU workload."""
import base64
import io
import json
import os
from pathlib import Path
import sys
import time

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump

destination=Path('D:/project/moegaMoePod/benchMark测试/tilexr-independent-mem-20261216')
prepared=json.loads((destination/'prepare-v1.json').read_text(encoding='utf-8'))
assert prepared['build']['status']=='PREPARED' and prepared['build']['build_exit']==0
baseline_files=[]
base=destination.parent
visited=0;deadline=time.monotonic()+15
for directory,dirs,files in os.walk(base):
    visited+=1
    dirs[:]=[d for d in dirs if d not in {'raw','site','src','.git','__pycache__'}]
    if visited>5000 or time.monotonic()>deadline:break
    for filename in files:
        path=Path(directory)/filename
        if path.suffix.lower() not in {'.json','.log','.md','.txt'} or not any(w in str(path).lower() for w in ['hccl','qualification','baseline']):continue
        try:
            if path.stat().st_size>2*1024*1024:continue
            text=path.read_text(encoding='utf-8',errors='replace')[:65536]
        except OSError:continue
        if 'all_reduce_test' not in text and 'aiv_only' not in text:continue
        baseline_files.append(dict(path=str(path),aiv_only='aiv_only' in text,
            official_binary_named='all_reduce_test' in text,mentions_target_pair='7.248.102.57' in text and '7.248.102.58' in text))
        if len(baseline_files)>=24:break
    if len(baseline_files)>=24:break
node64=base64.b64encode((folder/'runtime_details_node.py').read_bytes()).decode()
deploy64=base64.b64encode((folder/'deploy_node.py').read_bytes()).decode()
remote='''import base64,concurrent.futures,json,shlex,subprocess
from pathlib import Path
stage=Path('/dev/shm/tilexr-independent-mem-deploy-4abdd6b8-v1');stage.mkdir(exist_ok=False)
node64=NODE64
deploy64=DEPLOY64
export="""import io,json,sys,tarfile
from pathlib import Path
root=Path('/dev/shm/tilexr-independent-mem-4abdd6b8-v1')
r=json.loads((root/'prepare.json').read_text());assert r['status']=='PREPARED' and r['build_exit']==0
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',dereference=True) as archive:
 for name in ['install','prepare.json','source-revision.txt']:archive.add(root/name,arcname=name)
"""
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',
 'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -'],input=export.encode(),capture_output=True,timeout=65)
assert p.returncode==0,'Native bundle export failed'
bundle=p.stdout;(stage/'bundle.tgz').write_bytes(bundle)
code='import base64;exec(base64.b64decode('+repr(deploy64)+'))'
command='docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.58',command],
 input=bundle,capture_output=True,timeout=65)
(stage/'deploy.stdout.log').write_bytes(p.stdout);(stage/'deploy.stderr.log').write_bytes(p.stderr)
try:deployment=json.loads(p.stdout)
except ValueError:deployment=dict(status='MISSING_RECEIPT',remote_exit=p.returncode)
assert p.returncode==0 and deployment['status']=='PREPARED','Native deployment failed; inspect the saved receipt'
def details(suffix):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),
  'python3 -c '+shlex.quote(code)+' '+str(suffix)],capture_output=True,text=True,timeout=55)
 (stage/('details-%d.stdout.log'%suffix)).write_text(p.stdout)
 (stage/('details-%d.stderr.log'%suffix)).write_text(p.stderr)
 return json.loads(p.stdout) if p.returncode==0 else dict(host=suffix,read_exit=p.returncode)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:hosts=list(pool.map(details,[57,58]))
record=dict(npu_started=False,deployment=deployment,hosts=hosts)
(stage/'result.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
'''.replace('NODE64',repr(node64)).replace('DEPLOY64',repr(deploy64))
compile(remote,'native-deploy-and-details','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=210))
record['windows_baseline_candidates']=baseline_files
path=destination/'deploy-and-details-v1.json'
path.write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(path)
print(json.dumps(record))
