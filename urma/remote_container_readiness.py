"""检查指定 POD 容器的开发环境；不初始化 NPU、不修改容器配置。"""
import json
import subprocess


QUERY = r'''
import glob, importlib.metadata as metadata, json, os, pathlib, platform, shutil, subprocess, sys

def run(argv, timeout=8):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return {'exit': p.returncode, 'version': p.stdout.splitlines()[0][:180] if p.returncode == 0 and p.stdout else None}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'error': type(exc).__name__}

out = {'python': sys.executable, 'python_version': platform.python_version(), 'uid': os.getuid(), 'architecture': platform.machine(), 'npu_initialized': False}
out['packages'] = {}
for name in ('torch', 'torch-npu', 'numpy', 'ninja', 'tilelang', 'pybind11'):
    try:
        out['packages'][name] = metadata.version(name)
    except metadata.PackageNotFoundError:
        out['packages'][name] = None
out['tools'] = {name: shutil.which(name) for name in ('bash', 'cmake', 'ninja', 'g++', 'gcc', 'git', 'make', 'bisheng', 'ccec', 'urma_admin')}
out['tool_versions'] = {name: run([path, '--version']) for name, path in out['tools'].items() if path and name in ('cmake', 'g++', 'bisheng')}
out['active_paths'] = {key: {'value': os.environ.get(key), 'exists': pathlib.Path(os.environ[key]).exists() if os.environ.get(key) else False} for key in ('ASCEND_HOME_PATH', 'ASCEND_OPP_PATH', 'ASCEND_DRIVER_PATH', 'TILEXR_INSTALL')}
roots = list(dict.fromkeys([os.environ.get('ASCEND_HOME_PATH', ''), '/usr/local/Ascend/ascend-toolkit/latest', '/usr/local/Ascend/cann/latest'] + sorted(glob.glob('/usr/local/Ascend/cann-*'))))
out['toolkits'] = []
for value in roots[:8]:
    root = pathlib.Path(value)
    if not value or not root.is_dir():
        continue
    item = {'root': value, 'realpath': str(root.resolve()), 'env_script': (root / 'set_env.sh').is_file(), 'versions': []}
    for rel in ('version.info', 'compiler/version.info', 'runtime/version.info', 'opp/version.info', 'ascend_toolkit_install.info', 'aarch64-linux/ascend_toolkit_install.info'):
        f = root / rel
        if f.is_file() and f.stat().st_size < 65536:
            selected = [line.strip()[:240] for line in f.read_text(errors='replace').splitlines() if '=' in line and (line.split('=', 1)[0].strip().lower() in ('version', 'innerversion', 'compatible_version', 'required_package_runtime_version', 'required_package_driver_version'))]
            if selected:
                item['versions'].append({'file': rel, 'fields': selected[:6]})
    item['components'] = {rel: (root / rel).exists() for rel in ('opp', 'include/acl/acl.h', 'aarch64-linux/include/acl/acl.h', 'include/urma/urma_api.h', 'include/pto/comm/async/urma/urma_types.hpp', 'tools/bisheng_compiler/bin/bisheng', 'bin/bisheng', 'aarch64-linux/lib64/libascendcl.so', 'lib64/libascendcl.so', 'aarch64-linux/lib64/libruntime.so')}
    out['toolkits'].append(item)
out['devices'] = [{'path': value, 'readable': os.access(value, os.R_OK), 'writable': os.access(value, os.W_OK)} for value in sorted(set(glob.glob('/dev/davinci*') + glob.glob('/dev/devmm_svm') + glob.glob('/dev/hisi_hdc') + glob.glob('/dev/uburma*')))[:24]]
out['driver'] = {}
for value in ('/usr/local/Ascend/driver/version.info', '/usr/local/Ascend/driver/ascend_install.info'):
    f = pathlib.Path(value)
    if f.is_file() and f.stat().st_size < 65536:
        out['driver'][value] = [line.strip()[:160] for line in f.read_text(errors='replace').splitlines() if '=' in line and line.split('=', 1)[0].strip().lower() in ('version', 'innerversion', 'driver_version')][:4]
out['comm_libraries'] = sorted(set(glob.glob('/usr/lib64/liburma*') + glob.glob('/usr/lib/aarch64-linux-gnu/liburma*') + glob.glob('/usr/local/Ascend/*/lib64/liburma*') + glob.glob('/usr/local/Ascend/*/aarch64-linux/lib64/liburma*')))[:16]
out['work_roots'] = []
for value in ('/workspace', '/work', '/data', '/tmp', '/dev/shm'):
    root = pathlib.Path(value)
    if root.is_dir():
        usage = shutil.disk_usage(root)
        row = {'path': value, 'writable': os.access(value, os.W_OK), 'free_gib': round(usage.free / 2**30, 2)}
        if value in ('/workspace', '/work', '/data'):
            row['test_repositories'] = [str(p) for p in list(root.iterdir())[:80] if p.is_dir() and any((p / marker).exists() for marker in ('tools/urma_coalesce_bench', 'tests/comm_scenarios', 'testing/comm_scenarios'))][:8]
        out['work_roots'].append(row)
out['hostname'] = platform.node()
print(json.dumps(out))
'''


def main():
    report = {'probe': 'pod-container-readiness-v1', 'npu_test_run': False, 'containers': []}
    for name in ('deepep_test_zzy', 'triton-test'):
        item = {'name': name}
        try:
            p = subprocess.run(['docker', 'inspect', name], capture_output=True, text=True, timeout=8)
            item['inspect_exit'] = p.returncode
            if p.returncode:
                report['containers'].append(item)
                continue
            data = json.loads(p.stdout)[0]
            hc = data['HostConfig']
            item['running'] = data['State']['Running']
            item['configuration'] = {'network': hc.get('NetworkMode'), 'ipc': hc.get('IpcMode'), 'privileged': hc.get('Privileged'), 'shm_size': hc.get('ShmSize'), 'working_dir': data['Config'].get('WorkingDir'), 'device_count': len(hc.get('Devices') or []), 'mounts': [{'destination': mount['Destination'], 'writable': mount.get('RW')} for mount in data.get('Mounts', [])][:16]}
            p = subprocess.run(['docker', 'exec', '-i', name, 'python3', '-'], input=QUERY, capture_output=True, text=True, timeout=55)
            item['probe_exit'] = p.returncode
            if p.returncode == 0:
                item['environment'] = json.loads(p.stdout)
            else:
                item['failure_category'] = 'PYTHON_PROBE_FAILED'
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            item['failure_category'] = type(exc).__name__
        report['containers'].append(item)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
