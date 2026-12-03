import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess

result = {'read_only': True, 'kernel_launch': False, 'uid': os.getuid(), 'machine': platform.machine(), 'boot_sha256': hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest(), 'tools': {name: shutil.which(name) for name in ('python3', 'cmake', 'g++', 'bisheng', 'npu-smi', 'ip')}, 'toolkits': []}
for root in sorted(Path('/usr/local/Ascend').glob('*')):
    candidates = [root] + ([root / 'latest'] if root.is_dir() else [])
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        if (candidate / 'include/acl/acl.h').is_file() or (candidate / 'aarch64-linux/include/acl/acl.h').is_file():
            versions = []
            for name in ('version.cfg', 'version.info', 'aarch64-linux/ascend_toolkit_install.info'):
                path = candidate / name
                if path.is_file():
                    versions.extend(line.strip()[:180] for line in path.read_text(errors='replace').splitlines() if re.match(r'(version|Version|package_version|cann_version|version_dir)\s*=', line))
            result['toolkits'].append({'path': str(candidate), 'realpath': str(candidate.resolve()), 'environment_script': str(candidate / 'set_env.sh') if (candidate / 'set_env.sh').is_file() else None, 'version_fields': versions[:6], 'compiler_present': (candidate / 'compiler/ccec_compiler/bin/bisheng').is_file(), 'driver_header_present': (candidate / 'aarch64-linux/include/driver/ascend_hal.h').is_file()})
result['driver_paths'] = {path: Path(path).exists() for path in ('/usr/local/Ascend/driver/kernel/inc/ascend_hal.h', '/usr/local/Ascend/driver/lib64/driver/libascend_hal.so', '/usr/local/Ascend/driver/lib64/libascend_hal.so')}
rootinfo = Path('/etc/hccl_rootinfo.json')
result['rootinfo_present'] = rootinfo.is_file()
if rootinfo.is_file():
    data = json.loads(rootinfo.read_text())
    result['rootinfo_metadata'] = {'sha256': hashlib.sha256(rootinfo.read_bytes()).hexdigest(), 'rank_entries': len(data.get('rank_list', [])), 'topology_field_present': 'topo_file_path' in data}
summary = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=12) if result['tools']['npu-smi'] else None
result['npu_summary_exit'] = summary.returncode if summary else None
result['npu_model_evidence'] = [line.strip()[:200] for line in summary.stdout.splitlines() if re.search(r'Ascend|Chip Name|NPU Name|Soc Name|950|910', line)][:8] if summary else []
def probe(device):
    if not result['tools']['npu-smi']:
        return {'device': device, 'state': 'indeterminate'}
    try:
        p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, text=True, timeout=10)
        pids = sorted(set(int(value) for value in re.findall(r'Process id\s*:\s*(\d+)', p.stdout)))
        recognized = bool(re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', p.stdout))
        valid = p.returncode == 0 and (recognized or bool(pids))
        return {'device': device, 'exit': p.returncode, 'recognized': recognized, 'pids': pids, 'state': ('busy' if pids else 'idle') if valid else 'indeterminate'}
    except subprocess.TimeoutExpired:
        return {'device': device, 'state': 'indeterminate', 'error_class': 'TimeoutExpired'}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    result['devices'] = list(pool.map(probe, range(8)))
result['all_requested_devices_idle'] = all(row['state'] == 'idle' for row in result['devices'])
result['free_bytes_root'] = shutil.disk_usage('/root').free
if result['tools']['ip']:
    interfaces = json.loads(subprocess.run(['ip', '-j', 'addr', 'show'], capture_output=True, text=True, timeout=5, check=True).stdout)
    result['target_interfaces'] = [{'name': row['ifname'], 'addresses': [addr['local'] for addr in row.get('addr_info', []) if addr.get('local') in ('141.62.19.18', '141.62.19.63')]} for row in interfaces if any(addr.get('local') in ('141.62.19.18', '141.62.19.63') for addr in row.get('addr_info', []))]
print(json.dumps(result))
