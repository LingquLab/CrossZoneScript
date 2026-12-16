"""Compile the user-pinned EP16 benchmark and diagnostics without opening an NPU."""
import base64, hashlib, io, json, os, subprocess, sys, tarfile
from pathlib import Path
payload=json.loads(sys.stdin.read())
root=Path('/dev/shm/tilexr-p2plat-162582-4abdd6b8-v1')
prior=json.loads((root/'prepare.json').read_text())
assert prior['status']=='BUILD_FAILED' and prior['npu_started'] is False and prior['revision']==payload['revision']
(root/'prepare-failed-v1.json').write_text(json.dumps(prior,indent=2))
with tarfile.open(fileobj=io.BytesIO(base64.b64decode(payload['archive'])),mode='r:gz') as archive:
 archive.extractall(root/'source',filter='data')
(root/'source-revision.txt').write_text(payload['revision'])
command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
export PATH="$ASCEND_HOME_PATH/compiler/ccec_compiler/bin:$ASCEND_HOME_PATH/tools/bisheng_compiler/bin:$PATH"
if [ ! -r /usr/local/Ascend/driver/kernel/inc ] && [ -d "$ASCEND_HOME_PATH/aarch64-linux/include/driver" ]; then
 mkdir -p driver-shim/kernel driver-shim/lib64
 ln -s "$ASCEND_HOME_PATH/aarch64-linux/include/driver" driver-shim/kernel/inc
 ln -s /usr/local/Ascend/driver/lib64/driver driver-shim/lib64/driver
 export ASCEND_DRIVER_PATH="$PWD/driver-shim"
fi
cmake -S source -B core-v2 -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950 -DCMAKE_CCE_COMPILER="$(command -v bisheng || command -v ccec)" -DCMAKE_CCE_LINKER="$(command -v ld.lld)" -DBUILD_TESTING=OFF -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_DIAGNOSTICS=ON -DTILEXR_BUILD_RDMA=OFF -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PWD/install" -DCMAKE_INSTALL_LIBDIR=lib
cmake --build core-v2 -j8
cmake --install core-v2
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
with (root/'build-v2.log').open('x') as log:
 p=subprocess.run(['bash','-c',command],cwd=root,env=dict(os.environ,TMPDIR=str(root/'tmp')),stdout=log,stderr=subprocess.STDOUT,timeout=440)
record=dict(revision=payload['revision'],root=str(root),build_exit=p.returncode,npu_started=False,status='PREPARED' if p.returncode==0 else 'BUILD_FAILED',sdk=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()))
record['sha256']={str(q.relative_to(root/'install')):hashlib.sha256(q.read_bytes()).hexdigest() for q in (root/'install').rglob('*') if q.is_file() and (q.suffix in ('.so','.o') or q.name=='tilexr_ep16_comm_bench')}
if p.returncode:
 record['errors']=[line[:300] for line in (root/'build-v2.log').read_text(errors='replace').splitlines() if any(w in line.lower() for w in ['error:', 'failed','not found'])][-8:]
else:
 dry=json.loads((root/'dry-run.json').read_text());assert dry['status']=='DRY_RUN_OK' and len(dry['cases'])==16
 assert all(c['bytes_per_sender']==61440 and c['workers_per_sender']==1 and c['senders']==1 for c in dry['cases'])
 record['dry_run']=dry
(root/'prepare.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record));raise SystemExit(p.returncode)
