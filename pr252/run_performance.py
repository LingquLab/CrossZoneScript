"""Run the matched candidate URMA/CCU comparison on ma-0 only."""
from pathlib import Path
import subprocess, json, shlex

root='/home/ma-user/work/pr252-b12d6fac/ma-0'
here=Path(__file__).resolve().parent
p=subprocess.run(['scp',str(here/'dispatch_remote.py'),str(here/'performance_remote.py'),'ma-0:'+root+'/'],capture_output=True,text=True,timeout=50)
if p.returncode:raise SystemExit(p.returncode)
command='source /usr/local/Ascend/ascend-toolkit/set_env.sh; exec python3 '+root+'/performance_remote.py'
p=subprocess.run(['ssh','-o','BatchMode=yes','ma-0','bash -c '+shlex.quote(command)],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=2550)
stage=Path('D:/cross_zone/pr252-b12d6fac')
(stage/'performance-candidate-4096-r1.stdout').write_text(p.stdout,encoding='utf-8')
(stage/'performance-candidate-4096-r1.stderr').write_text(p.stderr,encoding='utf-8')
print(json.dumps({'exitCode':p.returncode,'summary':p.stdout[-32000:],'errorTail':p.stderr[-700:]}))
raise SystemExit(p.returncode)
