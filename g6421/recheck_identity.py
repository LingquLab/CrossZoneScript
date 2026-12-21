# Copyright (c) 2026 TileXR Project.
# 用本作业独立known_hosts仅查询身份与原配置摘要；身份不符则停止，不改系统和旧信任记录。
from connection import *
import json,hashlib
probe="from pathlib import Path;import socket,json,hashlib;print(json.dumps({'hostname':socket.gethostname(),'rootinfo_sha256':hashlib.sha256(Path('/etc/hccl_rootinfo.json').read_bytes()).hexdigest()}))"
rows=[]
for i in range(8):
 p=cloud(i,'python3 -c '+shlex.quote(probe),timeout=60);(evidence/('identity-recheck-'+str(i)+'.err')).write_bytes(p.stderr);assert p.returncode==0,'SSH identity recheck failed '+str(i)
 d=json.loads(p.stdout.decode(errors='replace').splitlines()[-1]);old=json.loads((evidence/('node%d.json'%i)).read_text());assert d['hostname']==names[i] and d['rootinfo_sha256']==old['rootinfo_sha256'],'job identity changed'
 rows.append({'node':i,**d})
(evidence/'identity-recheck.json').write_text(json.dumps(rows,indent=2));print(json.dumps({'status':'PASS','job_scoped_known_hosts':str(known_hosts),'nodes':rows}))
