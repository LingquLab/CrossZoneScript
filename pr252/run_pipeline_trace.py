"""Build a separate diagnostic variant and run one bounded ma-0 trace case."""
from pathlib import Path
import subprocess,json,shlex
root='/home/ma-user/work/pr252-b12d6fac/ma-0';here=Path(__file__).resolve().parent
files=['dispatch_remote.py','build_trace_remote.sh','pipeline_trace_remote.py']
p=subprocess.run(['scp']+[str(here/f) for f in files]+['ma-0:'+root+'/'],capture_output=True,text=True,timeout=50)
if p.returncode:raise SystemExit(p.returncode)
command='bash '+root+'/build_trace_remote.sh && source /usr/local/Ascend/ascend-toolkit/set_env.sh && python3 '+root+'/pipeline_trace_remote.py'
p=subprocess.run(['ssh','-o','BatchMode=yes','ma-0','bash -c '+shlex.quote(command)],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=1500)
stage=Path('D:/cross_zone/pr252-b12d6fac')
(stage/'pipeline-trace-r1.stdout').write_text(p.stdout,encoding='utf-8')
(stage/'pipeline-trace-r1.stderr').write_text(p.stderr,encoding='utf-8')
print(json.dumps({'exitCode':p.returncode,'summary':p.stdout[-40000:],'errorTail':p.stderr[-700:]}));raise SystemExit(p.returncode)
