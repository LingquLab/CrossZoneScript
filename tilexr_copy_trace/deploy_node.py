"""展开独立测试产物并检查源码版本、全部文件哈希和动态库，不启动 benchmark。"""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile

root = Path(__ROOT__)
existed = root.exists()
if not existed:
    root.mkdir()
    with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()), mode='r:gz') as archive:
        archive.extractall(root, filter='data')
record = json.loads((root / 'prepare.json').read_text())
assert record.get('kernel_entry_verified') is True and record.get('exporter_preflight') is True
assert record['revision'] == __REVISION__ and record['status'] == 'PREPARED'
for name, digest in record['sha256'].items():
    assert hashlib.sha256((root / 'install' / name).read_bytes()).hexdigest() == digest
tool=root/'install/share/tilexr/peer_send/export_copy_trace.py'
compile(tool.read_text(),str(tool),'exec')
command = '''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
if [ -x "$toolchain-g++" ]; then
 stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
 export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
fi
export LD_LIBRARY_PATH="$PWD/install/lib:$LD_LIBRARY_PATH"
ldd install/bin/tilexr_peer_send_host
'''
process = subprocess.run(['bash', '-c', command], cwd=root, capture_output=True, text=True, timeout=30)
(root / 'deploy-ldd.log').write_text(process.stdout + process.stderr)
sdk = str(Path('/usr/local/Ascend/ascend-toolkit/latest').resolve())
valid = process.returncode == 0 and 'not found' not in process.stdout and sdk == record['sdk']
summary = dict(status='PREPARED' if valid else 'PREFLIGHT_FAILED', revision=record['revision'],
               root=str(root), sdk=sdk, cpu_preflight_exit=process.returncode,
               files_verified=len(record['sha256']), sha256=record['sha256'], npu_started=False,
               device_binary_executed=False, existing=existed)
print(json.dumps(summary))
raise SystemExit(0 if valid else 1)
