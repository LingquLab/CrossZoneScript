"""Read per-NPU PCIe locations and derive nearest NICs without launching kernels."""
import concurrent.futures
import glob
import json
import os
import pathlib
import re
import subprocess

nics = []
for p in sorted(pathlib.Path('/sys/class/infiniband').glob('*')):
    nics.append({'name': p.name, 'pci_path': str((p / 'device').resolve())})


def mapping(device):
    p = subprocess.run(['npu-smi', 'info', '-t', 'board', '-i', str(device)],
                       capture_output=True, text=True, timeout=15)
    assert p.returncode == 0, 'NPU board query failed'
    match = re.search(r'PCIe Bus Info\s*:\s*([0-9a-fA-F:.]+)', p.stdout)
    assert match, 'PCIe location missing'
    bdf = match.group(1).lower()
    path = str((pathlib.Path('/sys/bus/pci/devices') / bdf).resolve())
    distances = [(len(pathlib.Path(os.path.commonpath([path, n['pci_path']])).parts), n['name']) for n in nics]
    depth = max(d for d, _ in distances)
    nearest = [name for d, name in distances if d == depth]
    return {'device': device, 'pci': bdf, 'pci_path': path, 'nearest_nics': nearest}


with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    devices = list(pool.map(mapping, range(16)))
records = []
for pattern in ['/root/*hccl*', '/root/*/reports/*hccl*', '/root/*/logs/*hccl*',
                '/tmp/*hccl*', '/usr/local/Ascend/ascend-toolkit/latest/tools/hccl*']:
    records.extend(glob.glob(pattern))
print(json.dumps({'devices': devices, 'nics': nics, 'hccl_related_paths': sorted(set(records))[:20]}))
