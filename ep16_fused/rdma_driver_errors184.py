import json,subprocess
from transport import find_ssh
CODE=r'''
import json,pathlib,subprocess,re
out={'host':'90.90.93.184','read_only':True}
p=subprocess.run(['journalctl','-k','-b','--no-pager','--since','2026-12-09 18:09:00','--until','2026-12-09 18:12:00'],capture_output=True,text=True,timeout=25)
lines=[x[:700] for x in p.stdout.splitlines() if re.search(r'ERROR|ERR\]|fail|invalid|denied|unsupported|not support|smmu.*fault',x,re.I)]
out['kernel_errors']={'rc':p.returncode,'lines':lines[:35]}
paths=[]
for base in ['/usr/local/Ascend/cann-9.3.0/lib64','/usr/local/Ascend/driver/lib64']:
 b=pathlib.Path(base)
 for name in ['libhccl.so','libhcomm.so','libhccp.so','libascend_hal.so']:
  for p in list(b.rglob(name))[:3]:paths.append({'file':str(p),'resolved':str(p.resolve()),'bytes':p.stat().st_size})
out['libraries']=paths
p=subprocess.run(['bash','--noprofile','--norc','-c','source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1; printf "%s" "$LD_LIBRARY_PATH"'],capture_output=True,text=True,timeout=15)
out['cann_library_search_path']=p.stdout[:3500]
print(json.dumps(out,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=CODE,text=True,capture_output=True,timeout=90)
assert p.returncode==0,p.stderr[-1200:]
print(p.stdout.strip())
