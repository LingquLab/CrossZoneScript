import json, logging, shlex
from run_pod94_99 import parse_9499_hosts, ssh_exec, check_all_idle
logging.disable(logging.CRITICAL)
u,entries=parse_9499_hosts()
occ=check_all_idle(entries,u)
if any(occ.values()):
 print(json.dumps({'status':'BLOCKED','reason':'NPU busy or indeterminate','occupancy':occ,'npu_work_started':False}))
 raise SystemExit(1)
h,pw=next((h,p) for h,p in entries if h=='141.61.94.99')
code=r'''
import pathlib, subprocess, json, re, shutil, os
rev='25cd25c5044393bae81dcf0d4c4457bfb4b12a88'
root=pathlib.Path('/mnt/share/t00953803/PR14-Y6YnPvaW')
work=root/'integrated-25cd25c-bs32'
work.mkdir(exist_ok=True)
assert not (work/'started').exists(), 'prior execution exists; inspect before replay'
repo=pathlib.Path('/mnt/share/megamoe_compile_e261_25cd25c5/source')
actual=subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip()
assert actual==rev
snapshot=list(pathlib.Path('/mnt/share/megamoe_ep64_integrated_e261/src/candidate/.megamoe-runs/code').glob(rev+'-*'))
snapshot=[p for p in snapshot if p.is_dir()]
assert len(snapshot)==1
exts=list((snapshot[0]/'deep_gemm').glob('_C*.so'))
assert len(exts)==1
shutil.copy2(exts[0],repo/'deep_gemm'/exts[0].name)
s=(root/'run_candidate.sh').read_text()
s=re.sub(r'combine_sentinel\s*=\s*policy\.combine_sentinel\s*,?', '',s)
s='\n'.join(l for l in s.splitlines() if 'combine_sentinel' not in l)+'\n'
assert 'with_baseline=False' in s
s=s.replace('with_baseline=False','with_baseline=True')
script=work/'run_candidate.sh'; script.write_text(s)
# Preserve auxiliary launcher location resolution in the private copy.
for name in ('ssh_node.sh','preflight147.py'):
 if (root/name).is_file(): shutil.copy2(root/name,work/name)
env=os.environ.copy()
env.update(REPO_DIR=str(repo),LOG_DIR=str(work/'logs'),BS_LIST='32',SKIP_BUILD='1',CLOCK_ALIGN='0',ENABLE_TIMER='0',WORKER_RUNTIME='host')
(work/'started').write_text(rev)
with (work/'launcher.log').open('w') as log:
 p=subprocess.run(['bash',str(script)],cwd=str(root),env=env,stdout=log,stderr=subprocess.STDOUT,timeout=1500)
text=(work/'launcher.log').read_text(errors='replace')
markers=[l[:220] for l in text.splitlines() if any(k in l.lower() for k in ['correct','precision','error','failed','traceback','verify','diff','passed'])][-18:]
print(json.dumps({'revision':rev,'launcher_rc':p.returncode,'with_baseline':True,'runtime':'host','bs':32,'evidence':markers,'log_dir':str(work),'note':'Launcher may include performance only after its correctness checks; inspect evidence before claiming precision PASS.'}))
raise SystemExit(p.returncode)
'''
rc,out,err=ssh_exec(h,u,pw,['python3','-c',code],timeout=1600)
print(out[-12000:])
if err: print(json.dumps({'error_excerpt':err[-1800:]}))
raise SystemExit(rc)
