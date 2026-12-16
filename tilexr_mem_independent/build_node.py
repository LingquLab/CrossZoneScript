"""CPU-only private TileXR build; never initialize an NPU in preparation."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

payload=json.loads(sys.stdin.read())
root=Path('/dev/shm/tilexr-independent-mem-4abdd6b8-v1')
root.mkdir(exist_ok=False)
(root/'source').mkdir();(root/'tmp').mkdir()
with tarfile.open(fileobj=io.BytesIO(base64.b64decode(payload['archive'])),mode='r:gz') as archive:
    archive.extractall(root/'source',filter='data')
(root/'source-revision.txt').write_text(payload['revision'])
command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake -S source -B core -DBUILD_TESTING=OFF -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_DIAGNOSTICS=OFF -DTILEXR_BUILD_RDMA=OFF -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PWD/install" -DCMAKE_INSTALL_LIBDIR=lib
cmake --build core -j8
cmake --install core
cmake -S source/tests/memory/peer_send -B probe -DTILEXR_PREFIX="$PWD/install" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PWD/install" -DCMAKE_INSTALL_LIBDIR=lib
cmake --build probe -j8
cmake --install probe
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
if [ -x "$toolchain-g++" ]; then
 stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
 export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
fi
export LD_LIBRARY_PATH="$PWD/install/lib:$LD_LIBRARY_PATH"
ldd install/bin/tilexr_peer_send_host > ldd.txt
! rg 'not found' ldd.txt
'''
# Some target containers have grep but no rg. This check consumes only our ldd output.
command=command.replace("! rg 'not found' ldd.txt", "! grep 'not found' ldd.txt")
with (root/'build.log').open('x') as log:
    r=subprocess.run(['bash','-c',command],cwd=root,env=dict(os.environ,TMPDIR=str(root/'tmp')),
                     stdout=log,stderr=subprocess.STDOUT,timeout=390)
record=dict(revision=payload['revision'],root=str(root),build_exit=r.returncode,npu_started=False,
            status='PREPARED' if r.returncode==0 else 'BUILD_FAILED',
            sdk=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()))
record['sha256']={str(p.relative_to(root/'install')):hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in (root/'install').rglob('*') if p.is_file() and (p.suffix in ('.so','.o') or p.name=='tilexr_peer_send_host')}
if r.returncode:
    lines=(root/'build.log').read_text(errors='replace').splitlines()
    record['errors']=[x[:350] for x in lines if any(w in x.lower() for w in ['error:', 'fatal', 'not found', 'failed'])][-8:]
(root/'prepare.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
raise SystemExit(r.returncode)
