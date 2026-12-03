"""仅读取资格测试时间窗口的 HCCL 首错、动态库和本机网卡，不重新启动测试。"""
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys

args = json.loads(base64.urlsafe_b64decode(sys.argv[1]))
session = Path('/home/c00996840/ai/TileXR/validation/c9791fa9-c47b-4bfc-85f4-4493217b2fbe')
root = session / 'qualification-1415-once'
begin = (root / 'request.json').stat().st_mtime - 3
end = (root / 'result.json').stat().st_mtime + 3
result = {'status': 'PASS', 'read_only': True, 'time_window_epoch': [begin, end], 'plog_evidence': []}
for base in [root / 'plog', Path('/root/ascend/log'), Path('/var/log/npu')]:
    if not base.is_dir():
        continue
    for directory, children, files in os.walk(base):
        if len(Path(directory).relative_to(base).parts) >= 4:
            children[:] = []
        for filename in files:
            path = Path(directory) / filename
            stat = path.stat()
            if not begin <= stat.st_mtime <= end or stat.st_size > 16 * 1024 * 1024:
                continue
            if not re.search(r'plog|host|hccl', str(path), re.I):
                continue
            with path.open('rb') as stream:
                stream.seek(max(0, stat.st_size - 128 * 1024))
                text = stream.read().decode(errors='replace')
            lines = [line[:900] for line in text.splitlines() if re.search(
                r'HcclGetRootInfo|ERROR|GetRootInfo|socket.*fail|interface.*fail|nic.*fail|errno|feature.*support', line, re.I)]
            if lines:
                result['plog_evidence'].append({'path': str(path), 'first_errors': lines[:6]})
            if len(result['plog_evidence']) >= 6:
                break
        if len(result['plog_evidence']) >= 6:
            break
    if len(result['plog_evidence']) >= 6:
        break
env = dict(os.environ)
env.update(json.loads((session / args['build_run_id'] / 'run-env.json').read_text()))
env.update(json.loads((session / args['mpi_run_id'] / 'mpi-env.json').read_text()))
command = subprocess.run(['ldd', '/usr/local/Ascend/cann-9.2.T101/tools/hccl_test/bin/all_reduce_test'], capture_output=True, env=env, timeout=10)
result['hccl_ldd'] = command.stdout.decode(errors='replace').splitlines()
command = subprocess.run(['ip', '-brief', 'address'], capture_output=True, timeout=10)
result['interface_addresses'] = command.stdout.decode(errors='replace').splitlines()[:25]
print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)
