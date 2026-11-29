"""Retry original URMA only after validating task-local platform representations."""
from pathlib import Path
import subprocess,json
here=Path(__file__).resolve().parent;root='/home/ma-user/work/pr252-b12d6fac/ma-0'
p=subprocess.run(['scp',str(here/'dispatch_remote.py'),str(here/'normalize_topology_remote.py'),'ma-0:'+root+'/'],capture_output=True,text=True,timeout=50)
if p.returncode:raise SystemExit(p.returncode)
command="'source /usr/local/Ascend/ascend-toolkit/set_env.sh; python3 "+root+"/normalize_topology_remote.py && PR252_ROOTINFO_PATH="+root+"/rootinfo-normalized.json python3 "+root+"/dispatch_remote.py baseline-urma-smoke-r2 baseline udma 256 2'"
p=subprocess.run(['ssh','-o','BatchMode=yes','ma-0','bash','-c',command],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=620)
stage=Path('D:/cross_zone/pr252-b12d6fac');(stage/'urma-r2.stdout').write_text(p.stdout,encoding='utf-8');(stage/'urma-r2.stderr').write_text(p.stderr,encoding='utf-8')
print(json.dumps({'exitCode':p.returncode,'summary':p.stdout[-14000:],'errorTail':p.stderr[-800:]}));raise SystemExit(p.returncode)
