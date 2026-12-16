"""Build only the 512-byte-aligned destination Host code in a new private install; preserve the measured kernel and runtime."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

payload=json.loads(sys.stdin.read())
original=Path('/dev/shm/tilexr-independent-mem-4abdd6b8-v1')
old=json.loads((original/'prepare.json').read_text())
assert old['status']=='PREPARED' and old['revision']=='f97c02867c450c66318ab9046a62079ff6f4c113'
for name,digest in payload['base_sha256'].items():
    assert hashlib.sha256((original/'install'/name).read_bytes()).hexdigest()==digest
root=Path('/dev/shm/tilexr-align512-4abdd6b8-v1');root.mkdir(exist_ok=False)
shutil.copytree(original/'install',root/'install')
(root/'source').mkdir()
for name,text in payload['files'].items():
    assert name in ['host.cpp','contract.h']
    (root/'source'/name).write_text(text,encoding='utf-8')
command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
arch=$(uname -m)
g++ -std=c++14 -O2 -Wl,-z,relro,-z,now -s \
 -I"$PWD/install/include" -I"$PWD/source" \
 -I"$ASCEND_HOME_PATH/$arch-linux/include" -I"$ASCEND_HOME_PATH/$arch-linux/pkg_inc" \
 -I"$ASCEND_HOME_PATH/$arch-linux/pkg_inc/runtime" -I"$ASCEND_HOME_PATH/include" \
 source/host.cpp -L"$PWD/install/lib" -ltilexr-peer-send -ltile-comm \
 -L"$ASCEND_HOME_PATH/$arch-linux/lib64" -L"$ASCEND_HOME_PATH/lib64" -lascendcl -lpthread \
 -Wl,-rpath-link,"$PWD/install/lib" -o install/bin/tilexr_peer_send_host
export LD_LIBRARY_PATH="$PWD/install/lib:$LD_LIBRARY_PATH"
ldd install/bin/tilexr_peer_send_host > ldd.txt
! grep 'not found' ldd.txt
'''
with (root/'build.log').open('x') as log:
    p=subprocess.run(['bash','-c',command],cwd=root,stdout=log,stderr=subprocess.STDOUT,timeout=75)
record=dict(revision=payload['revision'],base_revision=old['revision'],status='PREPARED' if p.returncode==0 else 'BUILD_FAILED',
    build_exit=p.returncode,npu_started=False,root=str(root),
    source_sha256={name:hashlib.sha256(text.encode()).hexdigest() for name,text in payload['files'].items()})
record['sha256']={name:hashlib.sha256((root/'install'/name).read_bytes()).hexdigest() for name in payload['base_sha256']}
for name,digest in payload['base_sha256'].items():
    if name!='bin/tilexr_peer_send_host':assert record['sha256'][name]==digest,'A data-plane artifact changed'
if p.returncode:
    record['errors']=[s[:300] for s in (root/'build.log').read_text(errors='replace').splitlines() if any(w in s.lower() for w in ['error','failed','not found'])][-6:]
(root/'prepare.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
if p.returncode:raise SystemExit(1)
