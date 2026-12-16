# Copyright (c) 2026 TileXR Project.
# 分发已构建产物并核验哈希，检查 MPI/SSH 启动条件，不使用 NPU。
from pathlib import Path
import json,base64,hashlib,shlex,concurrent.futures
from remote_preflight import ns,root
remote_root='/cache/grouped-validation-d6ed91a6'
evidence=root/'deploy-fixed-evidence';evidence.mkdir(exist_ok=True)
def call(i,cmd,data=None,timeout=120,label='query'):
 p=ns['cloud'](i,'set -e; '+cmd,input=data,capture_output=True,timeout=timeout)
 (evidence/('%s-node%d.out'%(label,i))).write_bytes(p.stdout);(evidence/('%s-node%d.err'%(label,i))).write_bytes(p.stderr)
 if p.returncode:raise RuntimeError('remote stage '+label+' node '+str(i)+' code '+str(p.returncode))
 return p.stdout
folders=['baseline-fixed/off-v2','candidate-fixed/on-v2','candidate-fixed/off-v2']
members=' '.join(f+'/'+item for f in folders for item in ['install','alltoall_verify'])
call(0,'cd '+remote_root+'; tar czf artifacts.tgz '+members,label='package')
raw=call(0,'echo GCPACKBEGIN; base64 -w0 '+remote_root+'/artifacts.tgz; echo; echo GCPACKEND',label='fetch-package')
data=base64.b64decode(raw.split(b'GCPACKBEGIN')[-1].split(b'GCPACKEND')[0])
assert data[:2]==b'\x1f\x8b'
digest=hashlib.sha256(data).hexdigest();(root/'artifacts.tgz').write_bytes(data)
def deploy(i):
 if i:
  cmd='mkdir -p '+remote_root+'; cat > '+remote_root+'/artifacts.tgz.part; echo '+shlex.quote(digest+'  '+remote_root+'/artifacts.tgz.part')+' | sha256sum -c -; mv '+remote_root+'/artifacts.tgz.part '+remote_root+'/artifacts.tgz; tar xzf '+remote_root+'/artifacts.tgz -C '+remote_root
  call(i,cmd,data,timeout=180,label='deploy')
 out=call(i,'sha256sum '+' '.join(remote_root+'/'+f+'/'+item for f in folders for item in ['alltoall_verify','install/lib/libtilexr-collectives.so']),label='hash')
 return {'node':i,'hashes':[l for l in out.decode(errors='replace').splitlines() if len(l)>66 and all(c in '0123456789abcdef' for c in l[:64])]}
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as p:rows=list(p.map(deploy,range(4)))
assert all([x.split()[0] for x in r['hashes']]==[x.split()[0] for x in rows[0]['hashes']] for r in rows)
print(json.dumps({'deployed':rows,'package_bytes':len(data),'package_sha256':digest}))
