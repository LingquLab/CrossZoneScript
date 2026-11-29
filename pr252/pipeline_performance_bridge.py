"""Run one performance phase and forward remote case progress to local stdout."""
from pathlib import Path
import subprocess,shlex,sys
def run(batch):
    here=Path(__file__).resolve().parent;root='/home/ma-user/work/pr252-b12d6fac/ma-0'
    p=subprocess.run(['scp',str(here/'pipeline_performance_remote.py'),str(here/'dispatch_remote.py'),'ma-0:'+root+'/'],capture_output=True,text=True,timeout=50)
    if p.returncode:raise SystemExit(p.returncode)
    stage=Path('D:/cross_zone/pr252-b12d6fac')
    command='source /usr/local/Ascend/ascend-toolkit/set_env.sh; exec python3 -u '+root+'/pipeline_performance_remote.py '+str(batch)
    with (stage/('pipeline-performance-r1-batch%d.stderr'%batch)).open('w',encoding='utf-8') as err, (stage/('pipeline-performance-r1-batch%d.stdout'%batch)).open('w',encoding='utf-8') as out:
        p=subprocess.Popen(['ssh','-o','BatchMode=yes','ma-0','bash -c '+shlex.quote(command)],stdout=subprocess.PIPE,stderr=err,text=True,encoding='utf-8',errors='replace')
        for line in p.stdout:
            out.write(line);out.flush();print(line,end='',flush=True)
        raise SystemExit(p.wait())
