"""Run baseline CCU only after the recorded original URMA case passed."""
from pathlib import Path
import subprocess, json, shlex

root = '/home/ma-user/work/pr252-b12d6fac/ma-0'
here = Path(__file__).resolve().parent
p = subprocess.run(['scp', str(here/'dispatch_remote.py'), 'ma-0:'+root+'/dispatch_remote.py'],
                   capture_output=True, text=True, timeout=50)
if p.returncode:
    raise SystemExit(p.returncode)
precheck = "import json; from pathlib import Path; r=Path('"+root+"'); d=json.loads((r/'runs/baseline-urma-smoke-r3/result.json').read_text()); assert d['transport']=='udma' and d['cleanupConfirmed'] and d['exitCodes']==[0]*8; assert (r/'rootinfo-eid-only.json').is_file()"
command = 'source /usr/local/Ascend/ascend-toolkit/set_env.sh; python3 -c '+shlex.quote(precheck)+' && PR252_ROOTINFO_PATH='+root+'/rootinfo-eid-only.json python3 '+root+'/dispatch_remote.py baseline-ccu-smoke-r1 baseline ccu 256 2'
p = subprocess.run(['ssh', '-o', 'BatchMode=yes', 'ma-0', 'bash -c '+shlex.quote(command)],
                   capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=620)
stage = Path('D:/cross_zone/pr252-b12d6fac')
(stage/'ccu-smoke-r1.stdout').write_text(p.stdout, encoding='utf-8')
(stage/'ccu-smoke-r1.stderr').write_text(p.stderr, encoding='utf-8')
print(json.dumps({'host':'ma-0', 'exitCode':p.returncode, 'summary':p.stdout[-18000:], 'errorTail':p.stderr[-700:]}))
raise SystemExit(p.returncode)
