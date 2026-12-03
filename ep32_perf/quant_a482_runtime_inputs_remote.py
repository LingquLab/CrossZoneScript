"""Prepare synthetic CPU Smooth and read-only occupancy/qualification evidence."""
import hashlib
import json
import os
import pathlib
import subprocess
import time


def main():
    root = pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
    root.mkdir(parents=True, exist_ok=False)
    checker = root / 'check_npu_status.py'
    checker.write_text(CHECKER_TEXT)
    inventory = root / 'env_list.json'
    inventory.write_text(json.dumps({'version': 1, 'defaults': {'devices': list(range(16)),
        'probe_timeout_seconds': 15}, 'environments': [{'name': 'host81', 'ssh': 'local'}]}))
    p = subprocess.run(['/usr/bin/python3', str(checker), str(inventory)], capture_output=True, text=True, timeout=60)
    (root / 'occupancy.stdout').write_text(p.stdout)
    (root / 'occupancy.stderr').write_text(p.stderr)
    occupancy = json.loads(p.stdout)
    devices = occupancy['environments'][0]['devices']
    result = {'host': '90.90.93.81', 'root': str(root), 'npu_kernel_launch': False,
              'checker_sha256': hashlib.sha256(checker.read_bytes()).hexdigest(),
              'occupancy_exit': p.returncode,
              'idle_devices': [x['id'] for x in devices if x['state'] == 'idle'],
              'busy_devices': [x['id'] for x in devices if x['state'] == 'busy'],
              'indeterminate_devices': [x['id'] for x in devices if x['state'] == 'unknown']}
    python = '/root/deepep-build-validation/ubxmatrix-o5-6473-v1/runtime/bin/python'
    code = '''import torch,numpy as np,pathlib,json,hashlib
root=pathlib.Path(ROOT)
g=torch.Generator(device='cpu').manual_seed(20261203)
smooth=torch.rand((1,7168),dtype=torch.float32,generator=g)
path=root/'smooth.fp32'
smooth.numpy().astype('<f4').tofile(str(path))
meta={'synthetic':True,'method':'CPU torch.rand; PR43 host-plan single-expert shape','torch_version':str(torch.__version__),'seed':20261203,'shape':[1,7168],'dtype':'FP32 little-endian','distribution':'uniform [0,1)','path':str(path),'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
(root/'smooth.metadata.json').write_text(json.dumps(meta,indent=2))
print(json.dumps(meta))
'''
    p = subprocess.run([python, '-c', 'ROOT=' + repr(str(root)) + '\n' + code],
                       capture_output=True, text=True, timeout=60)
    (root / 'smooth-generation.log').write_text(p.stdout + p.stderr)
    result['smooth_generation_exit'] = p.returncode
    if p.returncode == 0:
        result['smooth'] = json.loads((root / 'smooth.metadata.json').read_text())
    else:
        result['smooth_error'] = p.stderr.splitlines()[-1:]
    records = []
    started = time.monotonic()
    scanned = 0
    roots = [p for p in pathlib.Path('/root').iterdir() if p.is_dir() and
             any(x in p.name.lower() for x in ['tilexr', 'deepep', 'hccl', 'qualification'])]
    for base in roots:
        for directory, dirs, files in os.walk(base):
            depth = len(pathlib.Path(directory).relative_to(base).parts)
            dirs[:] = [d for d in dirs if depth < 6 and d not in ['.git', 'site-packages', '__pycache__',
                       'runtime', 'compat-venv', 'ASCEND_PROFILER_OUTPUT', 'node_modules', '3rdparty', 'third-party']]
            scanned += 1
            for name in files:
                lower = name.lower()
                if 'hccl' in lower and any(x in lower for x in ['qualif', 'baseline', 'result', 'receipt', 'summary']):
                    records.append(str(pathlib.Path(directory) / name))
            if scanned >= 12000 or time.monotonic() - started > 15:
                break
        if scanned >= 12000 or time.monotonic() - started > 15:
            break
    result['qualification_record_candidates'] = records[:10]
    binaries = []
    for base in ['/usr/local/Ascend/cann-9.3.0/tools/hccl_test',
                 '/usr/local/Ascend/cann-9.3.0/x86_64-linux/tools/hccl_test',
                 '/root/tilexr-link-6473-v1/env/cann/cann/tools/hccl_test', '/root/hccl_test']:
        p = pathlib.Path(base)
        if p.is_dir():
            binaries.extend(str(f) for f in p.glob('**/all_reduce_test') if f.is_file())
    result['official_hccl_binary_candidates'] = binaries[:5]
    result['qualification_search_bounded'] = scanned >= 12000 or time.monotonic() - started > 15
    (root / 'inputs-result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
