"""Install the exact compiled native bundle in a new private target directory, with CPU-only checks."""
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile

root=Path('/dev/shm/tilexr-independent-mem-4abdd6b8-v1')
existing=root.exists()
if not existing:
    root.mkdir(exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()),mode='r:gz') as archive:
        archive.extractall(root,filter='data')
record=json.loads((root/'prepare.json').read_text())
assert record['revision']=='f97c02867c450c66318ab9046a62079ff6f4c113' and record['status']=='PREPARED'
for name,expected in record['sha256'].items():
    assert hashlib.sha256((root/'install'/name).read_bytes()).hexdigest()==expected,'Bundle hash mismatch'
command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
if [ -x "$toolchain-g++" ]; then
 stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
 export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
fi
export LD_LIBRARY_PATH="$PWD/install/lib:$LD_LIBRARY_PATH"
ldd install/bin/tilexr_peer_send_host
'''
p=subprocess.run(['bash','-c',command],cwd=root,capture_output=True,text=True,timeout=25)
(root/'deploy-ldd.log').write_text(p.stdout+p.stderr)
valid=p.returncode==0 and 'not found' not in p.stdout
result=dict(root=str(root),revision=record['revision'],existing=existing,npu_started=False,cpu_preflight_exit=p.returncode,
            status='PREPARED' if valid else 'RUNTIME_DEPENDENCY_FAILED',
            sdk=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()),sha256=record['sha256'])
(root/'deploy.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
if not valid:raise SystemExit(1)
