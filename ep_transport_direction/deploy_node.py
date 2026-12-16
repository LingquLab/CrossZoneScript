"""Private CPU-only deployment; reject a partial or incompatible runtime."""
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile

suffix=int(sys.argv[1])
root=Path(('/tmp' if suffix in (55,56) else '/dev/shm')+'/ep-transport-4abdd6b8-v1')
if suffix!=57:
    root.mkdir(exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()),mode='r:gz') as archive:
        archive.extractall(root,filter='data')
for folder in ['tmp','logs']:(root/folder).mkdir(exist_ok=True)
record=json.loads((root/'manifest.json').read_text())
assert record['status']=='BUILT'
env=dict(os.environ,PYTHONPATH=str(root/'src')+':'+str(root/'site'),TMPDIR=str(root/'tmp'),PYTHONDONTWRITEBYTECODE='1')
command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
exec '''+shlex.join([sys.executable,str(root/'cpu_check.py'),str(root)])
p=subprocess.run(['bash','-c',command],env=env,cwd=root/'src',capture_output=True,text=True,timeout=60)
(root/'logs/cpu-preflight.stdout.log').write_text(p.stdout)
(root/'logs/cpu-preflight.stderr.log').write_text(p.stderr)
summary=dict(host='7.248.102.'+str(suffix),root=str(root),cpu_preflight_exit=p.returncode,npu_started=False,
             revision=record['revision'],status='PREPARED' if p.returncode==0 else 'PREPARE_FAILED')
if p.returncode==0:
    summary.update(json.loads(p.stdout.splitlines()[-1]))
    (root/'revision.txt').write_text(record['revision'])
    (root/'runtime_preflight.json').write_text(json.dumps(dict(exit=0,mode='CPU_ONLY')))
else:
    summary['errors']=(p.stderr.splitlines()[-6:] or p.stdout.splitlines()[-6:])
(root/'prepare.json').write_text(json.dumps(summary,indent=2))
print(json.dumps(summary))
sys.exit(p.returncode)
