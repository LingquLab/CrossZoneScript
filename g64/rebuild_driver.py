# Copyright (c) 2026 TileXR Project.
# 只重建独立测试驱动，保留原始产品Host/kernel及旧驱动以复核异常。
from connection import *
import json,base64,hashlib,concurrent.futures
for name in ['alltoall_verify.cpp','clock_pacing.h']:
 p=cloud(0,'cat > '+base+'/scripts/'+name,(Path(__file__).parent/name).read_bytes());assert p.returncode==0
for name in ['c192','interleave64']:
 for profile in ['off','on']:
  d=base+'/'+name+'/'+profile
  cmd='export LD_LIBRARY_PATH=/usr/local/openmpi/lib:/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64:${LD_LIBRARY_PATH:-}; mpicxx -O3 -std=c++17 '+base+'/scripts/alltoall_verify.cpp -I'+d+'/install/include -I/usr/local/Ascend/cann-9.2.2/aarch64-linux/include -L'+d+'/install/lib -L/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64 -ltilexr-collectives -ltilexr-diagnostics -ltile-comm -lascendcl -lhccl -pthread -Wl,-rpath,'+d+'/install/lib -o '+d+'/alltoall_verify-v2'
  p=cloud(0,cmd,timeout=120);(evidence/(name+'-'+profile+'-driver.err')).write_bytes(p.stderr);assert p.returncode==0
  p=cloud(0,'echo G64_BEGIN_MARKER; base64 -w0 '+d+'/alltoall_verify-v2; echo; echo G64_END_MARKER');assert p.returncode==0
  assert b'G64_BEGIN_MARKER' in p.stdout and b'G64_END_MARKER' in p.stdout
  raw=base64.b64decode(p.stdout.split(b'G64_BEGIN_MARKER')[-1].split(b'G64_END_MARKER')[0]);sha=hashlib.sha256(raw).hexdigest()
  def deploy(i):
   if i:
    p=cloud(i,'cat > '+d+'/alltoall_verify-v2; chmod 700 '+d+'/alltoall_verify-v2',raw);assert p.returncode==0
   p=cloud(i,'echo '+sha+'  '+d+'/alltoall_verify-v2 | sha256sum -c -');assert p.returncode==0
  with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(deploy,range(8)))
  print(json.dumps({'build':d,'driver_sha256':sha,'nodes':8}),flush=True)
