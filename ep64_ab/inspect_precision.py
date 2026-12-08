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
import ast
blocks=re.findall(r"<<['\"]?(\w+)['\"]?\n(.*?)\n\1",s,re.S)
workers=[]
for _,body in blocks:
 try: tree=ast.parse(body)
 except SyntaxError: continue
 calls=[]
 for n in ast.walk(tree):
  if isinstance(n,ast.Call):
   name=ast.unparse(n.func)
   if any(k in name for k in ['Case','correct','policy','run_fused','benchmark','Buffer']):
    calls.append({'call':name,'args':[ast.unparse(x) for x in n.args], 'kwargs':{x.arg:ast.unparse(x.value) for x in n.keywords}})
 workers.append(calls)
print(json.dumps({'calls':workers,'sentinel_uses':[{'line':i+1,'kind':'assert' if l.strip().startswith('assert ') else 'other'} for i,l in enumerate(lines) if 'combine_sentinel' in l], 'runtime_settings':re.findall(r'(?:runtime|WORKER_RUNTIME)[^\n]{0,160}',s)[:8]}))
'''
rc,out,err=ssh_exec(h,u,pw,['python3','-c',code],timeout=40)
assert rc==0 and not err, 'precision launcher inspection failed'
print(out.strip())
