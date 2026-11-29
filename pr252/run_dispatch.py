"""Run one bounded ma-0 Dispatch case and return correctness/cleanup evidence."""
from pathlib import Path
import subprocess,json,os
here=Path(__file__).resolve().parent
root='/home/ma-user/work/pr252-b12d6fac/ma-0'
args=json.loads(os.environ.get('CROSS_ZONE_ARGS_JSON','{}'))
# Initial case intentionally uses the already-tested baseline and original URMA.
p=subprocess.run(['scp',str(here/'dispatch_remote.py'),'ma-0:'+root+'/dispatch_remote.py'],capture_output=True,text=True,timeout=50)
if p.returncode:raise SystemExit(p.returncode)
p=subprocess.run(['ssh','-o','BatchMode=yes','ma-0','bash','-c',
    "'source /usr/local/Ascend/ascend-toolkit/set_env.sh; exec python3 "+root+"/dispatch_remote.py baseline-urma-smoke baseline udma 256 2'"],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=620)
stage=Path('D:/cross_zone/pr252-b12d6fac')
(stage/'baseline-urma-smoke.bridge.stdout').write_text(p.stdout,encoding='utf-8')
(stage/'baseline-urma-smoke.bridge.stderr').write_text(p.stderr,encoding='utf-8')
print(json.dumps({'host':'ma-0','exitCode':p.returncode,'summary':p.stdout[-14000:],'errorTail':p.stderr[-700:]}))
raise SystemExit(p.returncode)
