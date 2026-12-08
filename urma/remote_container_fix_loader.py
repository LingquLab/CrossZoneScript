"""将宿主机已有 provider 依赖放入任务目录，仅修改任务环境脚本。"""
import glob
import json
from pathlib import Path
import subprocess

CONTAINER = 'deepep_test_zzy'
ROOT = '/workspace/tilexr-env-86d5-q66rqjah'


def run(argv, timeout=15, source=None):
    return subprocess.run(argv, input=source, capture_output=True, text=True, timeout=timeout)


def main():
    report = {'probe': 'pod-container-loader-fix-v1', 'npu_initialized': False, 'container': CONTAINER,
              'workdir': ROOT, 'system_libraries_modified': False}
    candidates = sorted(set(glob.glob('/usr/lib64/libibv_extend.so.4*') +
                            glob.glob('/usr/lib/aarch64-linux-gnu/libibv_extend.so.4*') +
                            glob.glob('/usr/local/lib64/libibv_extend.so.4*')))
    candidates = [path for path in candidates if Path(path).is_file()]
    report['host_dependency_found'] = bool(candidates)
    if not candidates:
        print(json.dumps(report))
        return
    path = Path(candidates[0]).resolve()
    report['host_dependency'] = str(path)
    p = run(['docker', 'exec', CONTAINER, 'test', '-f', ROOT + '/env.sh'])
    report['existing_task_environment'] = p.returncode == 0
    if p.returncode:
        print(json.dumps(report))
        return
    p = run(['docker', 'exec', CONTAINER, 'mkdir', '-p', ROOT + '/lib'])
    report['directory_exit'] = p.returncode
    if p.returncode:
        print(json.dumps(report))
        return
    p = run(['docker', 'cp', str(path), CONTAINER + ':' + ROOT + '/lib/libibv_extend.so.4'])
    report['delivery_exit'] = p.returncode
    if p.returncode:
        print(json.dumps(report))
        return
    query = r'''
import ctypes, hashlib, json, os, pathlib, subprocess
root = pathlib.Path('/workspace/tilexr-env-86d5-q66rqjah')
setup = root / 'env.sh'
line = 'export LD_LIBRARY_PATH="' + str(root / 'lib') + ':${LD_LIBRARY_PATH:-}"\n'
text = setup.read_text()
if line not in text:
    setup.write_text(text + line)
library = root / 'lib/libibv_extend.so.4'
report = {'library_sha256': hashlib.sha256(library.read_bytes()).hexdigest(), 'loads': {}, 'npu_initialized': False}
code = "import ctypes,json; names=('libascendcl.so','libruntime.so','liburma.so','liburma_common.so','libhrn5.so'); result={};\nfor name in names:\n try:\n  ctypes.CDLL(name, mode=ctypes.RTLD_GLOBAL); result[name]={'loaded':True}\n except OSError as exc:\n  result[name]={'loaded':False,'loader_error':str(exc)[:400]}\nprint(json.dumps(result))"
p = subprocess.run(['bash', '-c', 'source "$1" >/dev/null 2>&1\nexec python3 -c "$2"', 'check', str(setup), code], capture_output=True, text=True, timeout=20)
report['load_check_exit'] = p.returncode
if p.returncode == 0:
    report['loads'] = json.loads(p.stdout)
report['all_required_libraries_load'] = bool(report['loads']) and all(item['loaded'] for item in report['loads'].values())
(root / 'loader-fix-report.json').write_text(json.dumps(report))
print(json.dumps(report))
'''
    p = run(['docker', 'exec', '-i', CONTAINER, 'python3', '-'], timeout=35, source=query)
    report['verify_exit'] = p.returncode
    if p.returncode == 0:
        report['verification'] = json.loads(p.stdout)
    print(json.dumps(report))


try:
    main()
except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
    print(json.dumps({'probe': 'pod-container-loader-fix-v1', 'error': type(exc).__name__}))
