import json, logging, shlex
from run_pod94_99 import parse_9499_hosts, ssh_exec
logging.disable(logging.CRITICAL)
u,entries=parse_9499_hosts()
h,pw=next((h,p) for h,p in entries if h=='141.61.94.99')
code=r'''
import pathlib, subprocess, json, re
root=pathlib.Path('/mnt/share/t00953803/PR14-Y6YnPvaW')
p=root/'run_candidate.sh'
s=p.read_text()
repo=root/'candidate'
def git(*args):
 r=subprocess.run(['git','-C',str(repo),*args],capture_output=True,text=True,timeout=15)
 return r.stdout.strip() if r.returncode==0 else 'UNAVAILABLE'
lines=s.splitlines()
keys=['precision','correct','skip','torchrun','python','ssh','rank','test','docker','source','BS_LIST','REPO_DIR']
selected=[(i+1,l[:220]) for i,l in enumerate(lines) if any(k.lower() in l.lower() for k in keys)]
print(json.dumps({'candidate_commit':git('rev-parse','HEAD'),'candidate_status':git('status','--porcelain')[:1000],'script_lines':len(lines),'entry_excerpt':selected[:8],'referenced_scripts':sorted(set(re.findall(r'[\w./-]+\.(?:py|sh)',s)))}))
'''
rc,out,err=ssh_exec(h,u,pw,['python3','-c',code],timeout=40)
assert rc==0 and not err, 'precision launcher inspection failed'
print(out.strip())
