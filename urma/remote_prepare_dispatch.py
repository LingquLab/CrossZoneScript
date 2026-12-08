"""在指定 POD 容器中构建固定提交，准备运行脚本；不启动 NPU 用例。"""
import json
import subprocess

QUERY = r'''
import hashlib, json, os, pathlib, subprocess

root = pathlib.Path('/workspace/tilexr-dispatch-86d5-' + REVISION[:12])
root.mkdir(exist_ok=True)
logs = root / 'logs'
logs.mkdir(exist_ok=True)
source = root / 'source'
report = {'revision': REVISION, 'root': str(root), 'container': 'deepep_test_zzy', 'status': 'RUNNING', 'npu_test_run': False, 'steps': {}}
env = dict(os.environ, GIT_TERMINAL_PROMPT='0')

def save():
    (root / 'prepare-report.json').write_text(json.dumps(report, indent=2))

def step(name, argv, timeout=60, cwd=None):
    report['active_stage'] = name
    save()
    with (logs / (name + '.log')).open('w') as log:
        p = subprocess.run(argv, cwd=cwd or root, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
    report['steps'][name] = p.returncode
    save()
    if p.returncode:
        raise RuntimeError(name)

try:
    setup = pathlib.Path('/workspace/tilexr-env-86d5-q66rqjah/env.sh')
    assert setup.is_file()
    p = subprocess.run(['bash', '-c', 'source "$1" >/dev/null 2>&1\nenv -0', 'prepare', str(setup)], capture_output=True, timeout=10)
    assert p.returncode == 0
    env.update(dict(part.split('=', 1) for part in p.stdout.decode().split('\0') if '=' in part))
    assert pathlib.Path(env['ASCEND_HOME_PATH']).resolve() == pathlib.Path('/usr/local/Ascend/cann-9.3.0')
    if not source.exists():
        step('git_init', ['git', 'init', str(source)])
        step('git_origin', ['git', '-C', str(source), 'remote', 'add', 'origin', 'https://github.com/LingquLab/TileXR.git'])
    step('git_fetch', ['git', '-C', str(source), 'fetch', '--depth', '1', 'origin', REVISION], timeout=120)
    step('git_checkout', ['git', '-C', str(source), 'checkout', '--detach', REVISION])
    actual = subprocess.run(['git', '-C', str(source), 'rev-parse', 'HEAD'], env=env, capture_output=True, text=True, timeout=8)
    assert actual.stdout.strip() == REVISION
    report['verified_revision'] = actual.stdout.strip()
    step('submodules', ['git', '-C', str(source), 'submodule', 'update', '--init', '--depth', '1', '3rdparty/spdlog', '3rdparty/picojson'], timeout=150)
    driver = pathlib.Path('/usr/local/Ascend/driver')
    driver_headers = pathlib.Path(env['ASCEND_HOME_PATH']) / 'aarch64-linux/include/driver'
    if not (driver / 'kernel/inc').is_dir() and driver_headers.is_dir():
        shim = root / 'driver-shim'
        (shim / 'kernel').mkdir(parents=True, exist_ok=True)
        (shim / 'lib64').mkdir(exist_ok=True)
        for destination, target in ((shim / 'kernel/inc', driver_headers), (shim / 'lib64/driver', driver / 'lib64/driver'), (shim / 'lib64/common', driver / 'lib64/common')):
            if target.exists() and not destination.exists():
                destination.symlink_to(target, target_is_directory=True)
        env['ASCEND_DRIVER_PATH'] = str(shim)
    install = root / 'install'
    step('sdk_configure', ['cmake', '-S', str(source), '-B', str(root / 'build/sdk'), '-DCMAKE_INSTALL_PREFIX=' + str(install), '-DTILEXR_BUILD_UNITEST=OFF', '-DTILEXR_BUILD_EP=OFF', '-DBUILD_TESTING=OFF', '-DTILEXR_BUILD_DIAGNOSTICS=ON', '-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950'], timeout=90)
    step('sdk_build', ['cmake', '--build', str(root / 'build/sdk'), '-j', '4'], timeout=360)
    step('sdk_install', ['cmake', '--install', str(root / 'build/sdk')], timeout=30)
    env['TILEXR_INSTALL'] = str(install)
    env['LD_LIBRARY_PATH'] = str(install / 'lib') + ':' + str(install / 'lib64') + ':' + env.get('LD_LIBRARY_PATH', '')
    step('bench_configure', ['cmake', '-S', str(source / 'tools/urma_coalesce_bench'), '-B', str(root / 'build/urma_sgl'), '-DASCEND_HOME_PATH=' + env['ASCEND_HOME_PATH'], '-DTILEXR_INSTALL=' + str(install)], timeout=60)
    step('bench_build', ['cmake', '--build', str(root / 'build/urma_sgl'), '-j', '4'], timeout=240)
    artifacts = [root / 'build/urma_sgl' / name for name in ('urma_bench', 'urma_probe', 'urma_hybrid_bench', 'urma_coalesce_kernel.o', 'urma_hybrid_kernel.o')]
    report['artifacts'] = []
    for path in artifacts:
        assert path.is_file() and path.stat().st_size > 0
        report['artifacts'].append({'name': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'bytes': path.stat().st_size})
    for name in ('urma_bench', 'urma_probe', 'urma_hybrid_bench'):
        p = subprocess.run(['ldd', str(root / 'build/urma_sgl' / name)], env=env, capture_output=True, text=True, timeout=10)
        (logs / (name + '-ldd.log')).write_text(p.stdout + p.stderr)
        assert p.returncode == 0 and 'not found' not in p.stdout
    step('base_dry_run', [env.get('PYTHON', 'python3'), str(source / 'tools/urma_coalesce_bench/run_dispatch.py'), '--build', str(root / 'build/urma_sgl'), '--output', str(root / 'results/base'), '--nodes', '8', '--node-index', '0', '--comm-ip', '141.61.94.99', '--scenarios', 'clos_fullmesh', '--bs', '32', '64', '128', '256', '512', '1024', '--qps', '8:8', '8:0', '6:2', '4:4', '--batches', '8', '--mesh-transports', 'urma', 'mem', '--dry-run'])
    matrix = [json.loads(line) for line in (logs / 'base_dry_run.log').read_text().splitlines()]
    report['base_cases'] = sum(len(item['cases']) for item in matrix)
    assert report['base_cases'] == 96 and len(matrix) == 4
    launch_env = root / 'env.sh'
    launch_env.write_text('#!/usr/bin/env bash\nsource ' + str(setup) + '\nexport ASCEND_DRIVER_PATH=' + env['ASCEND_DRIVER_PATH'] + '\nexport TILEXR_INSTALL=' + str(install) + '\nexport LD_LIBRARY_PATH="$TILEXR_INSTALL/lib:$TILEXR_INSTALL/lib64:${LD_LIBRARY_PATH:-}"\n')
    for kind, script, parameters in (
        ('base', 'run_dispatch.py', '--nodes 8 --port 28700 --timeout 300 --scenarios clos_fullmesh --bs 32 64 128 256 512 1024 --directions read write --qps 8:8 8:0 6:2 4:4 --builders single --packs 1 --batches 8 --mesh-transports urma mem'),
        ('hybrid', 'run_hybrid_dispatch.py', '--port 29100 --timeout 1200 --exp all --bs 32 64 128 256 512 1024 --pause-us 0 --core-modes shared split --mem-pcts 0 20 40 60 80 100 --early-k 1 --warmup 10 --samples 10')):
        launch = root / ('run-' + kind + '.sh')
        launch.write_text('#!/usr/bin/env bash\nset -e\nsource ' + str(launch_env) + '\n: "${NODE_INDEX:?需要节点编号0到7}"\n: "${BOOTSTRAP_IPV4:?需要首节点IPv4}"\nexec python3 ' + str(source / 'tools/urma_coalesce_bench' / script) + ' --build ' + str(root / 'build/urma_sgl') + ' --output ' + str(root / 'results' / kind) + ' --node-index "$NODE_INDEX" --comm-ip "$BOOTSTRAP_IPV4" ' + parameters + ' "$@"\n')
        launch.chmod(0o700)
    report['launchers'] = [str(root / 'run-base.sh'), str(root / 'run-hybrid.sh')]
    clean = subprocess.run(['git', '-C', str(source), 'status', '--porcelain'], env=env, capture_output=True, text=True, timeout=8)
    assert clean.returncode == 0 and not clean.stdout.strip()
    report['source_clean'] = True
    report['status'] = 'PASS'
except (AssertionError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
    report['status'] = 'FAIL'
    report['error_type'] = type(exc).__name__
    report['failure_stage'] = report.get('active_stage', 'environment')
save()
print(json.dumps(report))
'''


try:
    source = 'REVISION = ' + json.dumps(TASK_REVISION) + '\n' + QUERY
    p = subprocess.run(['docker', 'exec', '-i', 'deepep_test_zzy', 'python3', '-'],
                       input=source, capture_output=True, text=True, timeout=1100)
    report = {'probe': 'pod-dispatch-prepare-v1', 'container_exit': p.returncode}
    if p.returncode == 0:
        report['result'] = json.loads(p.stdout)
except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
    report = {'probe': 'pod-dispatch-prepare-v1', 'error': type(exc).__name__}
print(json.dumps(report))
