"""Resume only the verified ma-2 CPU build; preserve failed logs and source archives."""
from pathlib import Path
import json,subprocess
here=Path(__file__).resolve().parent
stage=Path('D:/cross_zone/pr252-b12d6fac')
remote='/home/ma-user/work/pr252-b12d6fac/ma-2'
p=subprocess.run(['scp',str(here/'build_remote.sh'),'ma-2:'+remote+'/build_remote.sh'],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60)
if p.returncode:
 (stage/'ma2-resume-upload-error.txt').write_text(p.stderr,encoding='utf-8')
 raise SystemExit(p.returncode)
p=subprocess.run(['ssh','-o','BatchMode=yes','ma-2','bash',remote+'/build_remote.sh'],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=1000)
(stage/'ma2-resume.stdout').write_text(p.stdout,encoding='utf-8')
(stage/'ma2-resume.stderr').write_text(p.stderr,encoding='utf-8')
result={'host':'ma-2','buildExitCode':p.returncode,'summary':p.stdout[-6000:],'stderrTail':p.stderr[-1000:],'deviceTestsRun':False}
(stage/'ma2-resume-result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result));raise SystemExit(p.returncode)
