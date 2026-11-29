"""Build and run the official HCCL AIV qualification once under ma-0 locks."""
from pathlib import Path
import subprocess,json
here=Path(__file__).resolve().parent
remote='/home/ma-user/work/pr252-b12d6fac/ma-0'
p=subprocess.run(['scp',str(here/'qualify_remote.py'),'ma-0:'+remote+'/qualify_remote.py'],capture_output=True,text=True,timeout=50)
if p.returncode:raise SystemExit(p.returncode)
p=subprocess.run(['ssh','-o','BatchMode=yes','ma-0','python3',remote+'/qualify_remote.py'],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=650)
stage=Path('D:/cross_zone/pr252-b12d6fac')
(stage/'ma0-qualification.stdout').write_text(p.stdout,encoding='utf-8')
(stage/'ma0-qualification.stderr').write_text(p.stderr,encoding='utf-8')
print(json.dumps({'exitCode':p.returncode,'summary':p.stdout[-9500:],'errorTail':p.stderr[-700:]}))
raise SystemExit(p.returncode)
