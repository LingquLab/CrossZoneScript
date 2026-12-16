# Copyright (c) 2026 TileXR Project.
# 仅重编包含统一初始化同步的独立测试程序，保持三个产品安装目录不变。
from pathlib import Path
from remote_preflight import ns,root
import json,shlex,base64,hashlib,concurrent.futures
base='/cache/grouped-validation-d6ed91a6';evidence=root/'harness-v3';evidence.mkdir(exist_ok=True)
def call(i,cmd,data=None,timeout=120,label='query'):
 p=ns['cloud'](i,'set -e; '+cmd,input=data,capture_output=True,timeout=timeout)
 (evidence/(label+'-node'+str(i)+'.out')).write_bytes(p.stdout);(evidence/(label+'-node'+str(i)+'.err')).write_bytes(p.stderr)
 if p.returncode:raise RuntimeError(label+' code '+str(p.returncode)+' '+p.stderr.decode(errors='replace')[-1000:])
 return p.stdout
src=(Path(__file__).parent/'alltoall_verify.cpp').read_bytes();call(0,'cat > '+base+'/scripts/alltoall_verify_v3.cpp',src,label='source')
results=[]
for folder in ['baseline/off-v2','candidate/on-v2','candidate/off-v2']:
 build=base+'/'+folder
 cmd='export LD_LIBRARY_PATH=/usr/local/openmpi/lib:/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64:${LD_LIBRARY_PATH:-}; mpicxx -O3 -std=c++17 '+base+'/scripts/alltoall_verify_v3.cpp -I'+build+'/install/include -I/usr/local/Ascend/cann-9.2.2/aarch64-linux/include -L'+build+'/install/lib -L/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64 -ltilexr-collectives -ltilexr-diagnostics -ltile-comm -lascendcl -lhccl -pthread -Wl,-rpath,'+build+'/install/lib -o '+build+'/alltoall_verify-v3'
 call(0,cmd,label=folder.replace('/','-')+'-compile')
 raw=call(0,'echo VBEGIN; base64 -w0 '+build+'/alltoall_verify-v3; echo; echo VEND',label=folder.replace('/','-')+'-fetch')
 binary=base64.b64decode(raw.split(b'VBEGIN')[-1].split(b'VEND')[0]);assert binary[:4]==b'\x7fELF';digest=hashlib.sha256(binary).hexdigest()
 for i in [1,2,3]:
  call(i,'cat > '+build+'/alltoall_verify-v3; chmod 700 '+build+'/alltoall_verify-v3; echo '+shlex.quote(digest+'  '+build+'/alltoall_verify-v3')+' | sha256sum -c -',binary,label=folder.replace('/','-')+'-deploy')
 results.append({'folder':folder,'driver_sha256':digest,'source_sha256':hashlib.sha256(src).hexdigest()})
print(json.dumps(results))
