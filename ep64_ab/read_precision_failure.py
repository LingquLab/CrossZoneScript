import json,logging
from run_pod94_99 import parse_9499_hosts,ssh_exec
logging.disable(logging.CRITICAL)
u,entries=parse_9499_hosts(); h,pw=next((h,p) for h,p in entries if h=='141.61.94.99')
code=r'''
import pathlib,json,subprocess
p=pathlib.Path('/mnt/share/t00953803/PR14-Y6YnPvaW/integrated-25cd25c-bs32')
logs=[]
for f in sorted(p.rglob('*.log'))[:12]:
 with f.open('rb') as h:
  h.seek(max(0,f.stat().st_size-6000)); text=h.read().decode('utf-8','replace')
 lines=[l[:250] for l in text.splitlines() if any(k in l.lower() for k in ['not found','no such','error','failed','traceback','command','import','syntax'])][-8:]
 logs.append({'file':str(f),'bytes':f.stat().st_size,'errors':lines})
r=subprocess.run(['pgrep','-af','integrated-25cd25c-bs32.*worker|worker.py.*integrated-25cd25c-bs32'],capture_output=True,text=True,timeout=10)
print(json.dumps({'started_marker':(p/'started').exists(),'logs':logs,'process_query_rc':r.returncode,'matching_process_count':len(r.stdout.splitlines())}))
'''
rc,out,err=ssh_exec(h,u,pw,['python3','-c',code],timeout=30)
assert rc==0 and not err
print(out.strip())
