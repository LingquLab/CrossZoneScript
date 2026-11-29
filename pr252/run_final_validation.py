"""Execute final fallback regression and matched transport measurements."""
from pathlib import Path
import subprocess,shlex
here=Path(__file__).resolve().parent;root='/home/ma-user/work/pr252-b12d6fac/ma-0'
p=subprocess.run(['scp',str(here/'final_validation_remote.py'),str(here/'dispatch_remote.py'),'ma-0:'+root+'/'],capture_output=True,text=True,timeout=50)
if p.returncode:raise SystemExit(p.returncode)
stage=Path('D:/cross_zone/pr252-b12d6fac')
command='source /usr/local/Ascend/ascend-toolkit/set_env.sh; exec python3 -u '+root+'/final_validation_remote.py'
with (stage/'pipeline-final-p512-r1.stderr').open('w',encoding='utf-8') as err, (stage/'pipeline-final-p512-r1.stdout').open('w',encoding='utf-8') as out:
    p=subprocess.Popen(['ssh','-o','BatchMode=yes','ma-0','bash -c '+shlex.quote(command)],stdout=subprocess.PIPE,stderr=err,text=True,encoding='utf-8',errors='replace')
    for line in p.stdout:
        out.write(line);out.flush();print(line,end='',flush=True)
    raise SystemExit(p.wait())
