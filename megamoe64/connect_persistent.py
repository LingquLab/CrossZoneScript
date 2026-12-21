"""Start a reusable, job-specific SSH shell; verify commands on the retained session."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

HOST='csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com'
TARGET='root@'+HOST
KEY='C:/Users/d00943142/.ssh/public_huabei3_fp8.pem'

def safe_error(value):
    text=value.decode(errors='replace') if isinstance(value,bytes) else str(value or '')
    for marker in ['ProxyCommand and ProxyJump are not supported','Authentication failed','Error reading SSH protocol banner','timed out','BadHostKey','host key','Connection refused','Unable to connect','Paramiko','No module named']:
        if marker.lower() in text.lower():return marker
    return 'Connection or command failed'

def main():
    log=Path.cwd()/'persistent-shell-check';log.mkdir(exist_ok=True)
    env=dict(os.environ)
    if importlib.util.find_spec('paramiko') is None:
        deps=Path.cwd()/'pshell-deps'
        deps.mkdir(exist_ok=True)
        env['PYTHONPATH']=str(deps.resolve())+os.pathsep+env.get('PYTHONPATH','')
        try:
            with (log/'pip.log').open('wb') as out:
                installed=subprocess.run([sys.executable,'-m','pip','install','--disable-pip-version-check','--target',str(deps),'--retries','1','--timeout','15','paramiko'],stdout=out,stderr=subprocess.STDOUT,timeout=120)
            if installed.returncode:
                print(json.dumps({'status':'BLOCKED','stage':'dependency_install','pip_exit':installed.returncode}));return 0
        except subprocess.TimeoutExpired:
            print(json.dumps({'status':'BLOCKED','stage':'dependency_install','error':'pip timeout'}));return 0
    cli=[sys.executable,str(Path(__file__).with_name('pshell.py'))]
    def run(label,args,timeout):
        start=time.monotonic()
        try:
            p=subprocess.run(cli+args,capture_output=True,text=True,timeout=timeout,env=env)
            (log/(label+'.stdout')).write_text(p.stdout,encoding='utf-8')
            (log/(label+'.stderr')).write_text(p.stderr,encoding='utf-8')
            return p.returncode,p.stdout,p.stderr,round(time.monotonic()-start,2)
        except subprocess.TimeoutExpired as e:return None,'',safe_error(e.stderr),round(time.monotonic()-start,2)
    code,out,err,elapsed=run('start',['start',TARGET,'--port','31139','--identity',KEY],45)
    if code!=0:
        print(json.dumps({'status':'BLOCKED','stage':'pshell_start','elapsed_seconds':elapsed,'reason':safe_error(err)}));return 0
    samples=[]
    for idx in range(2):
        code,out,err,elapsed=run('command'+str(idx),['exec','--timeout','15',TARGET,'--','hostname'],25)
        samples.append({'exit':code,'job_hostname_verified':'hyperinstance-fkkcr-00008' in out.splitlines(),'elapsed_seconds':elapsed,'state_reset':'state was reset' in err})
    code,out,err,elapsed=run('status',['status',TARGET],10)
    generation=None
    import re
    match=re.search(r'generation[=: ]+(\d+)',out,re.I)
    if match:generation=int(match.group(1))
    ok=all(x['exit']==0 and x['job_hostname_verified'] and not x['state_reset'] for x in samples)
    print(json.dumps({'status':'CONNECTED' if ok else 'BLOCKED','samples':samples,'generation':generation,'status_exit':code,'npu_started':False}))
    return 0

if __name__=='__main__':raise SystemExit(main())
