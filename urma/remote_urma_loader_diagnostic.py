"""只检查指定容器通信库的动态链接依赖，不初始化设备。"""
import json
import subprocess

QUERY = r'''
import ctypes, glob, json, os, pathlib, re, subprocess
root = pathlib.Path('/workspace/tilexr-env-86d5-q66rqjah')
assert (root / 'env.sh').is_file()
out = {'workdir': str(root), 'npu_initialized': False, 'loads': [], 'dependencies': []}
for mode in ('local', 'global'):
    row = {'mode': mode, 'libraries': {}}
    for name in ('liburma.so', 'liburma_common.so', 'libhrn5.so'):
        try:
            ctypes.CDLL(name, mode=os.RTLD_GLOBAL if mode == 'global' else os.RTLD_LOCAL)
            row['libraries'][name] = {'loaded': True}
        except OSError as exc:
            row['libraries'][name] = {'loaded': False, 'loader_error': str(exc)[:500]}
    out['loads'].append(row)
for value in sorted(set(glob.glob('/usr/lib64/libhrn5*') + glob.glob('/usr/lib64/urma/*hrn5*')))[:8]:
    path = pathlib.Path(value)
    item = {'path': value, 'realpath': str(path.resolve()), 'exists': path.exists()}
    if path.is_file():
        p = subprocess.run(['ldd', value], capture_output=True, text=True, timeout=8)
        item['ldd_exit'] = p.returncode
        item['missing'] = [line.strip()[:240] for line in p.stdout.splitlines() if 'not found' in line][:12]
    out['dependencies'].append(item)
out['available_candidate_dependencies'] = sorted(set(glob.glob('/usr/lib64/libnl*') + glob.glob('/usr/lib/aarch64-linux-gnu/libnl*') + glob.glob('/usr/lib64/libummu*')))[:20]
(root / 'urma-loader-diagnostic.json').write_text(json.dumps(out))
print(json.dumps(out))
'''

command = ['docker', 'exec', '-i', 'deepep_test_zzy', 'bash', '-c',
           'source /workspace/tilexr-env-86d5-q66rqjah/env.sh >/dev/null 2>&1\nexec python3 -']
try:
    result = subprocess.run(command, input=QUERY, capture_output=True, text=True, timeout=65)
    report = {'probe': 'pod-urma-loader-v1', 'container_exit': result.returncode}
    if result.returncode == 0:
        report['result'] = json.loads(result.stdout)
except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
    report = {'probe': 'pod-urma-loader-v1', 'error': type(exc).__name__}
print(json.dumps(report))
