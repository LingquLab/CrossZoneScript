# Copyright (c) 2026 TileXR Project.
# 只读检查新64P作业身份、工具、NPU状态与现有负载，不创建远端目录、不终止进程。
from connection import *
import json,concurrent.futures
probe=r'''import socket,os,json,subprocess,shutil
from pathlib import Path
def run(cmd):
 p=subprocess.run(cmd,capture_output=True,text=True,timeout=40);return {'code':p.returncode,'out':p.stdout,'err':p.stderr[-1000:]}
print(json.dumps({'hostname':socket.gethostname(),'user':os.geteuid(),'worker_hosts':os.environ.get('VC_WORKER_HOSTS',''),'job_matches':[k for k,v in os.environ.items() if '45a9b077-44f0-467c-9467-0e9bcd81c93d' in v],'npu':run(['npu-smi','info']),'processes':run(['ps','-eo','pid,comm']),'disk':run(['df','-h','/cache','/mnt/sfsturbo']),'mounts':run(['findmnt','-rn','-o','TARGET,FSTYPE']),'tools':{k:shutil.which(k) for k in ['mpirun','mpicxx','cmake','g++','bisheng','python3']},'cann':[str(x) for x in Path('/usr/local/Ascend').glob('cann*')]}))
'''
p=subprocess.run(gateway+['python3 -'],input=probe.encode(),capture_output=True,timeout=90)
(evidence/'gateway.out').write_bytes(p.stdout);(evidence/'gateway.err').write_bytes(p.stderr);assert p.returncode==0,'gateway preflight failed'
g=json.loads(p.stdout.decode(errors='replace').splitlines()[-1]);assert g['user']==0
print(json.dumps({'gateway':{k:g[k] for k in ['hostname','worker_hosts','job_matches','cann']}}),flush=True)
def one(i):
 p=cloud(i,'python3 -',probe.encode(),timeout=90)
 (evidence/('node%d.out'%i)).write_bytes(p.stdout);(evidence/('node%d.err'%i)).write_bytes(p.stderr)
 assert p.returncode==0,'node '+str(i)+' preflight failed'
 d=json.loads(p.stdout.decode(errors='replace').splitlines()[-1]);assert d['user']==0
 (evidence/('node%d.json'%i)).write_text(json.dumps(d,indent=2))
 smi=d['npu']['out'];proc=d['processes']['out']
 return {'node':i,'ip':hosts[i],'hostname':d['hostname'],'npu_code':d['npu']['code'],'npu_rows':[s.strip() for s in smi.splitlines() if any(x in s for x in ['Ascend',' OK ','Alarm','running processes'])],'npu_process_table':smi[smi.find('| NPU ID'):][-4000:],'compute_processes':[s.strip() for s in proc.splitlines() if any(x in s.lower() for x in ['python','alltoall','mpirun','hccl','pang','slow','detect'])][:25],'disk':d['disk'],'tools':d['tools'],'cann':d['cann']}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(one,range(8)))
(evidence/'preflight.json').write_text(json.dumps(rows,indent=2));print(json.dumps({'nodes':rows}))
assert all(d['npu_code']==0 for d in rows)
