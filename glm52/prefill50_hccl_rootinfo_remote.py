"""Bounded HCCL root-info diagnostics, using installed headers and task-owned logs."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
RUN = ROOT / 'prefill50-20261202-1/baseline-20261203-3'
WORK = ROOT / 'hccl-rootinfo-probe-1'
CANN = Path('/usr/local/Ascend/cann-9.2.2')
receipt = json.loads((RUN / 'launch-receipt.json').read_text())
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
device = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', '7'], capture_output=True, text=True, timeout=8)
assert device.returncode == 0 and re.search(r'NPU ID\s*:\s*7(?:\s|$)', device.stdout) and not re.search(r'Process id\s*:', device.stdout), 'Device 7 is not confirmed idle'
WORK.mkdir(exist_ok=False, mode=0o700)
cpp = r'''#include <acl/acl.h>
#include <hccl/hccl.h>
#include <cstdio>
#include <cstring>
int main(int argc, char** argv) {
    const bool initialize = argc == 2 && std::strcmp(argv[1], "after-device") == 0;
    int init = -1, device = -1, root = -1, reset = -1, finalize = -1;
    if (initialize) {
        init = static_cast<int>(aclInit(nullptr));
        if (init == 0) device = static_cast<int>(aclrtSetDevice(7));
    }
    if (!initialize || (init == 0 && device == 0)) {
        HcclRootInfo information{};
        root = static_cast<int>(HcclGetRootInfo(&information));
    }
    if (initialize && device == 0) reset = static_cast<int>(aclrtResetDevice(7));
    if (initialize && init == 0) finalize = static_cast<int>(aclFinalize());
    std::printf("GLM52_ROOTINFO_JSON {\"acl_init\":%d,\"set_device\":%d,\"root_info\":%d,\"reset_device\":%d,\"finalize\":%d,\"root_info_bytes\":%zu}\n", init, device, root, reset, finalize, sizeof(HcclRootInfo));
    return 0;
}
'''
(WORK / 'probe.cpp').write_text(cpp)
include = next(path for path in (CANN / 'include', CANN / 'aarch64-linux/include') if (path / 'hccl/hccl.h').is_file() and (path / 'acl/acl.h').is_file())
setup = 'source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1\nexport LD_LIBRARY_PATH=/usr/local/Ascend/driver/lib64/driver:/usr/local/openmpi/lib:${LD_LIBRARY_PATH:-}\nexec "$@"'
command = ['/bin/bash', '--noprofile', '--norc', '-c', setup, 'bash', 'g++', '-O2', '-std=c++17', str(WORK / 'probe.cpp'), '-I' + str(include), '-L' + str(CANN / 'lib64'), '-lhccl', '-lascendcl', '-o', str(WORK / 'probe')]
build = subprocess.run(command, capture_output=True, text=True, timeout=75)
(WORK / 'build.stdout').write_text(build.stdout)
(WORK / 'build.stderr').write_text(build.stderr)
assert build.returncode == 0, 'Root-info probe compilation failed; build log saved'
environment = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', setup, 'bash', '/usr/bin/env', '-0'], capture_output=True, timeout=15, check=True).stdout
base_environment = os.environ.copy()
for entry in environment.split(b'\0'):
    if b'=' in entry:
        key, value = entry.decode().split('=', 1)
        if key in ('PATH', 'LD_LIBRARY_PATH', 'PYTHONPATH') or key.startswith(('ASCEND_', 'CANN_', 'HCCL_', 'TOOLCHAIN_')):
            base_environment[key] = value
result = {'status': 'DIAGNOSTIC_COMPLETE', 'kernel_launch': False, 'physical_device_for_initialized_cases': 7, 'include_path': str(include), 'probe_sha256': hashlib.sha256((WORK / 'probe').read_bytes()).hexdigest(), 'cases': [], 'observed_unix': time.time()}
for context in ('before-device', 'after-device'):
    for network in ('automatic', 'explicit'):
        if context == 'after-device':
            current = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', '7'], capture_output=True, text=True, timeout=8)
            assert current.returncode == 0 and re.search(r'NPU ID\s*:\s*7(?:\s|$)', current.stdout) and not re.search(r'Process id\s*:', current.stdout), 'Device 7 occupancy changed before initialization'
        name = context + '-' + network
        logs = WORK / name
        logs.mkdir(mode=0o700)
        env = base_environment.copy()
        env.update(ASCEND_PROCESS_LOG_PATH=str(logs), ASCEND_GLOBAL_LOG_LEVEL='1', ASCEND_SLOG_PRINT_TO_STDOUT='1', HCCL_CONNECT_TIMEOUT='15')
        if network == 'explicit':
            env.update(HCCL_IF_IP='4.30.108.8', HCCL_SOCKET_IFNAME='ens0f0')
        else:
            env.pop('HCCL_IF_IP', None)
            env.pop('HCCL_SOCKET_IFNAME', None)
        started = time.time()
        proc = subprocess.run([str(WORK / 'probe'), context], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=35)
        (logs / 'stdout').write_text(proc.stdout)
        (logs / 'stderr').write_text(proc.stderr)
        rows = [json.loads(line.split('GLM52_ROOTINFO_JSON ', 1)[1]) for line in proc.stdout.splitlines() if line.startswith('GLM52_ROOTINFO_JSON ')]
        assert proc.returncode == 0 and len(rows) == 1, 'Probe process failed; task-local logs saved'
        combined = (proc.stdout + proc.stderr).lower()
        result['cases'].append({'context': context, 'network': network, 'exit': proc.returncode, 'api_returns': rows[0], 'seconds': time.time() - started, 'error_markers': {key: key in combined for key in ('permission denied', 'not initialized', 'invalid parameter', 'bind failed', 'failed to get', 'not support', 'error')}})
        (WORK / 'result.json').write_text(json.dumps(result))
after = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', '7'], capture_output=True, text=True, timeout=8)
result['device_idle_after'] = after.returncode == 0 and bool(re.search(r'NPU ID\s*:\s*7(?:\s|$)', after.stdout)) and not bool(re.search(r'Process id\s*:', after.stdout))
assert result['device_idle_after'], 'Device 7 still has process occupancy'
fast_work = RUN / 'fast-export-1'
if (fast_work / 'status.json').is_file():
    fast = json.loads((fast_work / 'status.json').read_text())
    result['private_export_snapshot'] = {key: fast[key] for key in ('status', 'pid', 'hook_check', 'profile', 'export_pid', 'exit_code', 'elapsed_export_seconds') if key in fast}
    result['private_export_snapshot']['active_hook_receipts'] = len([p for p in (fast_work / 'hook/receipts').glob('*.json') if p.stat().st_mtime >= fast.get('export_started_unix', float('inf'))])
(WORK / 'result.json').write_text(json.dumps(result))
print(json.dumps(result))
