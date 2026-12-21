# Copyright (c) 2026 TileXR Project.
# 核验新作业八节点身份、NPU与网络；仅读取，不终止进程或改系统配置。
from connection import *
import json,concurrent.futures
probe=r'''from pathlib import Path
import subprocess,json,socket,os,hashlib
def run(c):
 p=subprocess.run(c,capture_output=True,text=True,timeout=40);return {'code':p.returncode,'out':p.stdout,'err':p.stderr[-600:]}
print(json.dumps({'hostname':socket.gethostname(),'uid':os.geteuid(),'npu':run(['npu-smi','info']),'ip':run(['ip','-br','-4','addr']),'route':run(['ip','route','get','10.129.107.123']),'processes':run(['ps','-eo','pid,comm']),'storage':run(['df','-h','/cache','/mnt/sfsturbo']),'driver':Path('/usr/local/Ascend/driver/version.info').read_text()[:1200],'rootinfo_sha256':hashlib.sha256(Path('/etc/hccl_rootinfo.json').read_bytes()).hexdigest(),'worker_hosts':os.environ.get('VC_WORKER_HOSTS','')}))
'''
def one(i):
 p=cloud(i,'python3 -',probe.encode(),timeout=100);(evidence/('node%d.out'%i)).write_bytes(p.stdout);(evidence/('node%d.err'%i)).write_bytes(p.stderr);assert p.returncode==0,'preflight node '+str(i)
 d=json.loads(p.stdout.decode(errors='replace').splitlines()[-1]);assert d['hostname']==names[i] and d['uid']==0 and d['npu']['code']==0
 (evidence/('node%d.json'%i)).write_text(json.dumps(d,indent=2))
 return {'node':i,'hostname':d['hostname'],'npu_health':[s.strip() for s in d['npu']['out'].splitlines() if 'Ascend950' in s],'idle_cards':d['npu']['out'].count('No running processes found in NPU'),'ip':d['ip']['out'],'route':d['route']['out'],'driver':d['driver'].splitlines()[:3],'storage':d['storage'],'rootinfo_sha256':d['rootinfo_sha256'],'process_names':d['processes']['out'].splitlines()[-12:]}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,range(8)))
(evidence/'preflight.json').write_text(json.dumps(rows,indent=2));print(json.dumps(rows))
