# Copyright (c) 2026 TileXR Project.
# 对官方资格认证的实际初始化失败读取证据；不重跑资格认证，不运行TileXR算子。
from remote_preflight import ns,root
from pathlib import Path
import shlex,json
remote=r'''from pathlib import Path
import json,re,subprocess,time
roots=[Path('/root/ascend/log'),Path('/home/ma-user/ascend/log')]
files=[]
for root in roots:
 if root.exists(): files.extend(p for p in root.rglob('*') if p.is_file() and time.time()-p.stat().st_mtime<1800)
files=sorted(files,key=lambda p:p.stat().st_mtime,reverse=True)[:12]
rows=[]
for p in files:
 try:
  text=p.read_bytes()[-1500000:].decode(errors='replace')
  lines=[l[:800] for l in text.splitlines() if re.search(r'HcclGetRootInfo|GetRootInfo|\[ERROR\]|\bERROR\b|HCCL_SOCKET_IFNAME|No available|no available|error code',l)]
  if lines: rows.append({'path':str(p),'lines':lines[-6:]})
 except OSError: pass
def run(args):
 p=subprocess.run(args,capture_output=True,text=True,timeout=15);return p.stdout[-5000:]
print(json.dumps({'logs':rows,'ip':run(['ip','-br','-4','addr']),'driver_processes':run(['ps','-eo','pid,comm'])[-1500:]}))
'''
p=ns['cloud'](0,'python3 -c '+shlex.quote(remote),capture_output=True,timeout=60)
d=root/'qualification-evidence';(d/'init-evidence.out').write_bytes(p.stdout);(d/'init-evidence.err').write_bytes(p.stderr)
assert p.returncode==0
j=json.loads(p.stdout.decode(errors='replace').splitlines()[-1])
print(json.dumps(j))
s=json.loads((d/'summary.json').read_text());s['semantic_status']='FAIL';s['reason']='HcclGetRootInfo failed; all other ranks received invalid root data despite exit code 0'
(d/'summary.json').write_text(json.dumps(s,indent=2))
