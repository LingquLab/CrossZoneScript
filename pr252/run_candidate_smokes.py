"""Validate candidate URMA then CCU, stopping on the first failed case."""
from pathlib import Path
import subprocess, json, shlex

root = '/home/ma-user/work/pr252-b12d6fac/ma-0'
here = Path(__file__).resolve().parent
p = subprocess.run(['scp', str(here/'dispatch_remote.py'), 'ma-0:'+root+'/dispatch_remote.py'],
                   capture_output=True, text=True, timeout=50)
if p.returncode:
    raise SystemExit(p.returncode)
stage = Path('D:/cross_zone/pr252-b12d6fac')
for transport in ('udma', 'ccu'):
    name = 'candidate-'+transport+'-smoke-r1'
    command = 'source /usr/local/Ascend/ascend-toolkit/set_env.sh; PR252_ROOTINFO_PATH='+root+'/rootinfo-eid-only.json python3 '+root+'/dispatch_remote.py '+name+' candidate '+transport+' 256 2'
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', 'ma-0', 'bash -c '+shlex.quote(command)],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=620)
    (stage/(name+'.stdout')).write_text(p.stdout, encoding='utf-8')
    (stage/(name+'.stderr')).write_text(p.stderr, encoding='utf-8')
    print(json.dumps({'host':'ma-0', 'case':name, 'exitCode':p.returncode,
                      'summary':p.stdout[-18000:], 'errorTail':p.stderr[-700:]}), flush=True)
    if p.returncode:
        raise SystemExit(p.returncode)
