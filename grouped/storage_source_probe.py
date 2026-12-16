# Copyright (c) 2026 TileXR Project.
# 查看新四机真实挂载及设备占用证据，不分配设备。
from pathlib import Path
import json,concurrent.futures
from remote_preflight import ns,root
command="findmnt -rn -t ext4,xfs,nfs,nfs4,overlay,fuse.glusterfs,ceph -o TARGET,FSTYPE | head -30; ls -ld /root /home/ma-user /mnt /cache /data /home/ma-user/* 2>/dev/null; df -h /root /home/ma-user 2>/dev/null; npu-smi info"
def probe(i):
 p=ns['cloud'](i,command,capture_output=True,timeout=45)
 (root/'preflight'/('storage-node%d.out'%i)).write_bytes(p.stdout)
 out=p.stdout.decode(errors='replace')
 npu=out[out.find('+---'):] if '+---' in out else ''
 lines=npu.splitlines()
 saved=root/'preflight'/('node%d.json'%i)
 j=json.loads(saved.read_text()) if saved.exists() else {}
 return {'node':i,'code':p.returncode,'storage':out[:out.find('+---')] if '+---' in out else out[:4000],'npu_tail':lines[-40:],'tools':j.get('tools'),'active_test_processes':[x for x in j.get('processes',{}).get('out','').splitlines() if any(k in x.lower() for k in ['alltoall','collective','mpirun','orted','hccl'])]}
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(probe,range(4)))
print(json.dumps(rows))
assert all(x['code']==0 for x in rows)
