"""Compile the user-pinned EP16 benchmark and diagnostics without opening an NPU."""
import base64, hashlib, io, json, os, subprocess, sys, tarfile
from pathlib import Path
payload=json.loads(sys.stdin.read())
root=Path('/dev/shm/tilexr-p2plat-162582-4abdd6b8-v1')
root.mkdir(exist_ok=False);(root/'source').mkdir();(root/'tmp').mkdir()
with tarfile.open(fileobj=io.BytesIO(base64.b64decode(payload['archive'])),mode='r:gz') as archive:
 archive.extractall(root/'source',filter='data')
(root/'source-revision.txt').write_text(payload['revision'])
command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake -S source -B core -DBUILD_TESTING=OFF -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_DIAGNOSTICS=ON -DTILEXR_BUILD_RDMA=OFF -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PWD/install" -DCMAKE_INSTALL_LIBDIR=lib
cmake --build core -j8
cmake --install core
cmake -S source/tests/memory/ep16_comm_bench -B bench -DTILEXR_PREFIX="$PWD/install" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PWD/install" -DCMAKE_INSTALL_LIBDIR=lib
cmake --build bench -j8
ctest --test-dir bench --output-on-failure
cmake --install bench
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
if [ -x "$toolchain-g++" ]; then
 stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
 export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
fi
export LD_LIBRARY_PATH="$PWD/install/lib:$LD_LIBRARY_PATH"
ldd install/bin/tilexr_ep16_comm_bench > ldd.txt
! grep 'not found' ldd.txt
install/bin/tilexr_ep16_comm_bench --dry-run --suite p2p_lat --direction both --p2p-senders 1 --ub-buffers 2 > dry-run.json
'''
with (root/'build.log').open('x') as log:
 p=subprocess.run(['bash','-c',command],cwd=root,env=dict(os.environ,TMPDIR=str(root/'tmp')),stdout=log,stderr=subprocess.STDOUT,timeout=440)
record=dict(revision=payload['revision'],root=str(root),build_exit=p.returncode,npu_started=False,status='PREPARED' if p.returncode==0 else 'BUILD_FAILED',sdk=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()))
record['sha256']={str(q.relative_to(root/'install')):hashlib.sha256(q.read_bytes()).hexdigest() for q in (root/'install').rglob('*') if q.is_file() and (q.suffix in ('.so','.o') or q.name=='tilexr_ep16_comm_bench')}
if p.returncode:
 record['errors']=[line[:300] for line in (root/'build.log').read_text(errors='replace').splitlines() if any(w in line.lower() for w in ['error:', 'failed','not found'])][-8:]
else:
 dry=json.loads((root/'dry-run.json').read_text());assert dry['status']=='DRY_RUN_OK' and len(dry['cases'])==16
 assert all(c['bytes_per_sender']==61440 and c['workers_per_sender']==1 and c['senders']==1 for c in dry['cases'])
 record['dry_run']=dry
(root/'prepare.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record));raise SystemExit(p.returncode)
