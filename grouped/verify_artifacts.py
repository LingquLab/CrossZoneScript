# Copyright (c) 2026 TileXR Project.
# 用构建产物清单逐一复核四节点实际安装文件；不改文件。
from remote_preflight import ns,root
from pathlib import Path
import concurrent.futures,json,shlex,hashlib
base='/cache/grouped-validation-d6ed91a6';e=root/'final-evidence';e.mkdir(exist_ok=True)
folders=['baseline-fixed/off-v2','candidate-fixed/off-v2','candidate-fixed/on-v2','candidate-v3/off-v2','candidate-v3/on-v2'];manifests={};identities={}
for d in folders:
 code="from pathlib import Path;import json;print(json.dumps(Path("+repr(base+'/'+d+'/artifact-sha256.txt')+").read_text()))"
 p=ns['cloud'](0,'python3 -c '+shlex.quote(code),capture_output=True,timeout=60);assert p.returncode==0
 raw=json.loads(p.stdout.decode(errors='replace').splitlines()[-1]);assert len(raw.splitlines())==100;manifests[d]=raw
 identities[d]=[line for line in raw.splitlines() if '/kernels/' in line or line.endswith('/alltoall_verify') or line.endswith('/lib/libtilexr-collectives.so')]
def verify(i):
 results=[]
 for d,raw in manifests.items():
  p=ns['cloud'](i,'sha256sum -c -',input=raw.encode(),capture_output=True,timeout=90)
  (e/('artifact-check-'+str(i)+'-'+d.replace('/','-')+'.out')).write_bytes(p.stdout)
  (e/('artifact-check-'+str(i)+'-'+d.replace('/','-')+'.err')).write_bytes(p.stderr)
  assert p.returncode==0,'artifact mismatch node '+str(i)+' '+d
  results.append({'build':d,'verified_files':100,'manifest_sha256':hashlib.sha256(raw.encode()).hexdigest()})
 return {'node':i,'builds':results}
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(verify,range(4)))
result={'status':'PASS','actual_files_verified':2000,'nodes':rows,'kernel_and_driver_identities':identities};(e/'artifact-verification.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
