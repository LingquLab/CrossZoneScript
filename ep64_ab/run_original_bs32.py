import json,pathlib,time,shlex,logging
from concurrent.futures import ThreadPoolExecutor
import run_pod94_99 as run
logging.disable(logging.CRITICAL)
u,entries=run.parse_9499_hosts();h,pw=next((h,p) for h,p in entries if h=='141.61.94.99')
ROOT='/mnt/share/t00953803/PR14-Y6YnPvaW'
# Read provenance and original launcher's check structure without changing it.
probe=r'''
import ast,pathlib,json,re,subprocess,hashlib
root=pathlib.Path('/mnt/share/t00953803/PR14-Y6YnPvaW');s=(root/'run_candidate.sh').read_text()
repo=root/'candidate'
p=subprocess.run(['git','-C',str(repo),'rev-parse','HEAD'],capture_output=True,text=True,timeout=15)
assert p.returncode==0
report={'candidate_revision':p.stdout.strip(),'launcher_sha256':hashlib.sha256(s.encode()).hexdigest(),'baseline_arguments':re.findall(r'with_baseline\s*=\s*(True|False)',s),'worker_runtime_default':re.findall(r'runtime=\$\{WORKER_RUNTIME:-([^}]+)',s),'python_default':re.findall(r'python=\$\{PY_BIN:-([^}]+)',s),'log_dir_exists':(root/'repro-bs32').exists()}
workers=[]
for _,body in re.findall(r"<<['\"]?(\w+)['\"]?\n(.*?)\n\1",s,re.S):
 try:t=ast.parse(body)
 except SyntaxError:continue
 workers.append({'functions':[n.name for n in t.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))],'checking_calls':sorted(set(ast.unparse(n.func) for n in ast.walk(t) if isinstance(n,ast.Call) and any(k in ast.unparse(n.func).lower() for k in ('check','assert','baseline','reference','allclose')))),'assert_messages':[ast.unparse(n.msg)[:180] if n.msg else '(no message)' for n in ast.walk(t) if isinstance(n,ast.Assert)]})
report['worker_checks']=workers
print(json.dumps(report))
'''
rc,out,err=run.ssh_exec(h,u,pw,['python3','-c',probe],timeout=35);assert rc==0
print(json.dumps({'phase':'original_launcher_provenance','details':json.loads(out)}),flush=True)
deadline=time.monotonic()+120;idle=0
while time.monotonic()<deadline:
 occ=run.check_all_idle(entries,u);idle=idle+1 if not any(occ.values()) else 0
 if idle>=2:break
 time.sleep(5)
assert idle>=2,'NPU busy or indeterminate; original launcher not started'
# Preserve original files and existing LOG_DIR; unique outer receipt is separate.
code=r'''
import pathlib,subprocess,os,json,time
root=pathlib.Path('/mnt/share/t00953803/PR14-Y6YnPvaW')
receipt=root/('original-bs32-'+time.strftime('%Y%m%d-%H%M%S',time.gmtime())+'.launcher.log')
env=os.environ.copy()
env.update(REPO_DIR=str(root/'candidate'),LOG_DIR=str(root/'repro-bs32'),BS_LIST='32',SKIP_BUILD='1',CLOCK_ALIGN='0',ENABLE_TIMER='0')
# Use the original container default; do not inherit our earlier host override.
env.pop('WORKER_RUNTIME',None)
with receipt.open('x') as f:
 try:
  p=subprocess.run(['bash','run_candidate.sh'],cwd=str(root),env=env,stdout=f,stderr=subprocess.STDOUT,timeout=1500)
  rc=p.returncode
 except subprocess.TimeoutExpired:rc=124
text=receipt.read_text(errors='replace')
lines=[l[:350] for l in text.splitlines() if any(k in l.lower() for k in ('pass','fail','correct','precision','diff','error','traceback','log','skip','verify'))][-16:]
print(json.dumps({'launcher_rc':rc,'receipt':str(receipt),'log_dir':str(root/'repro-bs32'),'evidence':lines,'original_script_modified':False}))
raise SystemExit(rc)
'''
rc,out,err=run.ssh_exec(h,u,pw,['python3','-c',code],timeout=1600)
print(out.strip(),flush=True)
if err:print(json.dumps({'error_excerpt':err[-1500:]}),flush=True)
assert rc==0,'original launcher failed; read saved receipt before any retry'
