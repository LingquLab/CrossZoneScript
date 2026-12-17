"""在私有目录编译固定源码的 runtime、Host 和纯 AICore artifact，不启动设备。"""
import base64
import hashlib
import io
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tarfile

payload = json.loads(sys.stdin.read())
root = Path(payload['root'])
assert str(root).startswith('/dev/shm/tilexr-warm20-measure80-4abdd6b8-')
receipt = root / 'prepare.json'
if receipt.exists():
    record = json.loads(receipt.read_text())
    assert record['revision'] == payload['revision'] and record['status'] == 'PREPARED'
    for name, digest in record['sha256'].items():
        assert hashlib.sha256((root / 'install' / name).read_bytes()).hexdigest() == digest
    print(json.dumps(dict(record, reused=True)))
    raise SystemExit(0)
root.mkdir(exist_ok=False)
(root / 'source').mkdir()
(root / 'tmp').mkdir()
archive_bytes = base64.b64decode(payload['archive'])
with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode='r:gz') as archive:
    archive.extractall(root / 'source', filter='data')
(root / 'source-revision.txt').write_text(payload['revision'])
command = '''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake -S source -B core -DBUILD_TESTING=OFF -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_DIAGNOSTICS=OFF -DTILEXR_BUILD_RDMA=OFF -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PWD/install" -DCMAKE_INSTALL_LIBDIR=lib
cmake --build core -j8
cmake --install core
cmake -S source/tests/memory/peer_send -B probe -DTILEXR_PREFIX="$PWD/install" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PWD/install" -DCMAKE_INSTALL_LIBDIR=lib
cmake --build probe -j8
cmake --install probe
mkdir -p install/share/tilexr/peer_send
cp source/tests/memory/peer_send/export_copy_trace.py source/tests/memory/peer_send/COPY_TRACE.md install/share/tilexr/peer_send/
readelf -Ws install/lib/tilexr/kernels/tilexr_peer_send.o > kernel-symbols.txt
for entry in tilexr_peer_copy_trace tilexr_peer_send tilexr_peer_rtt; do
 grep -w "$entry" kernel-symbols.txt > /dev/null
done
python3 -c 'from pathlib import Path; p=Path("install/share/tilexr/peer_send/export_copy_trace.py"); compile(p.read_text(),str(p),"exec")'
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
if [ -x "$toolchain-g++" ]; then
 stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
 export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
fi
export LD_LIBRARY_PATH="$PWD/install/lib:$LD_LIBRARY_PATH"
ldd install/bin/tilexr_peer_send_host > ldd.txt
! grep 'not found' ldd.txt
'''
with (root / 'build.log').open('x') as log:
    try:
        process = subprocess.run(['bash', '-c', command], cwd=root,
                                 env=dict(os.environ, TMPDIR=str(root / 'tmp')),
                                 stdout=log, stderr=subprocess.STDOUT, timeout=420)
        exit_code = process.returncode
    except subprocess.TimeoutExpired:
        exit_code = 124
instruction_inspection='NOT_AVAILABLE'
if exit_code==0:
    sdk_root=Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()
    tools=list(sdk_root.glob('**/llvm-objdump'))
    if tools:
        try:
            with (root/'kernel-disassembly.txt').open('w') as out:
                decoded=subprocess.run([str(tools[0]),'-d',str(root/'install/lib/tilexr/kernels/tilexr_peer_send.o')],stdout=out,stderr=subprocess.PIPE,timeout=30)
            instruction_inspection='SAVED_FOR_REVIEW' if decoded.returncode==0 else 'TOOL_UNSUPPORTED'
        except (OSError,subprocess.TimeoutExpired):instruction_inspection='TOOL_UNSUPPORTED'
record = dict(revision=payload['revision'], runtime_revision=payload['revision'], root=str(root),
              build_exit=exit_code,kernel_entry_verified=exit_code==0,exporter_preflight=exit_code==0,
              instruction_inspection=instruction_inspection,npu_started=False, device_binary_executed=False,
              status='PREPARED' if exit_code == 0 else 'BUILD_FAILED',
              sdk=str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve()),
              source_archive_sha256=hashlib.sha256(archive_bytes).hexdigest())
record['sha256'] = {str(p.relative_to(root / 'install')): hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in (root / 'install').rglob('*') if p.is_file()}
if exit_code:
    record['errors'] = [line[:300] for line in (root / 'build.log').read_text(errors='replace').splitlines()
                        if any(word in line.lower() for word in ['error:', 'fatal', 'not found', 'failed'])][-8:]
receipt.write_text(json.dumps(record, indent=2))
print(json.dumps(record))
raise SystemExit(0 if exit_code == 0 else 1)
