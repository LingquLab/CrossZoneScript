"""在指定 POD 容器中构建固定提交，准备运行脚本；不启动 NPU 用例。"""
import json
import subprocess
import pathlib
import shutil
import sys

QUERY = r'''
import hashlib, json, os, pathlib, shutil, subprocess, tarfile

root = pathlib.Path(((ROOT_PREFIX or '/tmp/tilexr-native-86d5-') if RUNTIME=='host' else '/workspace/tilexr-dispatch-86d5-') + REVISION[:12])
root.mkdir(parents=True,exist_ok=True)
logs = root / 'logs'
logs.mkdir(exist_ok=True)
source = root / 'source'
report = {'revision': REVISION, 'root': str(root), 'runtime':RUNTIME,'container': None if RUNTIME=='host' else 'deepep_test_zzy', 'status': 'RUNNING', 'npu_test_run': False, 'steps': {}}
env = dict(os.environ, GIT_TERMINAL_PROMPT='0')

def extract_legacy(bundle,destination):
    for member in bundle.getmembers():
        name=pathlib.PurePosixPath(member.name)
        assert not name.is_absolute() and '..' not in name.parts and (member.isfile() or member.isdir()),'UNSAFE_ARCHIVE'
    bundle.extractall(destination)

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
    setup = pathlib.Path('/usr/local/Ascend/cann-9.3.0/set_env.sh' if RUNTIME=='host' else '/workspace/tilexr-env-86d5-q66rqjah/env.sh')
    assert setup.is_file()
    p = subprocess.run(['bash', '-c', 'source "$1" >/dev/null 2>&1\nenv -0', 'prepare', str(setup)], capture_output=True, timeout=10)
    assert p.returncode == 0
    env.update(dict(part.split('=', 1) for part in p.stdout.decode().split('\0') if '=' in part))
    assert pathlib.Path(env['ASCEND_HOME_PATH']).resolve() == pathlib.Path('/usr/local/Ascend/cann-9.3.0')
    env.setdefault('ASCEND_DRIVER_PATH','/usr/local/Ascend/driver')
    if RUNTIME=='host':
        env['LD_LIBRARY_PATH']='/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:'+env.get('LD_LIBRARY_PATH','')
    cmake='/usr/bin/cmake' if RUNTIME=='host' and pathlib.Path('/usr/bin/cmake').is_file() else 'cmake'
    archive = pathlib.Path(ARCHIVE)
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == ARCHIVE_SHA256
    source.mkdir(exist_ok=True)
    with tarfile.open(archive) as bundle:
        bundle.extractall(source, filter='data') if hasattr(tarfile,'data_filter') else extract_legacy(bundle,source)
    report['verified_revision'] = REVISION
    report['source_archive_sha256'] = ARCHIVE_SHA256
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
    if SDK_REVISION:
        previous = pathlib.Path(((ROOT_PREFIX or '/tmp/tilexr-native-86d5-') if RUNTIME=='host' else '/workspace/tilexr-dispatch-86d5-') + SDK_REVISION[:12])
        previous_report = json.loads((previous / 'prepare-report.json').read_text())
        assert previous_report.get('runtime','container')==RUNTIME
        assert previous_report['status'] == 'PASS' and previous_report['verified_revision'] == SDK_REVISION
        report['active_stage'] = 'sdk_reuse'
        shutil.copytree(previous / 'install', install, symlinks=True, dirs_exist_ok=True)
        report['steps']['sdk_reuse'] = 0
        report['sdk_source_revision'] = SDK_REVISION
        save()
    else:
        step('sdk_configure', [cmake, '-S', str(source), '-B', str(root / 'build/sdk'), '-DCMAKE_INSTALL_PREFIX=' + str(install), '-DTILEXR_BUILD_UNITEST=OFF', '-DTILEXR_BUILD_EP=OFF', '-DBUILD_TESTING=OFF', '-DTILEXR_BUILD_DIAGNOSTICS=ON', '-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950'], timeout=90)
        step('sdk_build', [cmake, '--build', str(root / 'build/sdk'), '-j', '4'], timeout=360)
        step('sdk_install', [cmake, '--install', str(root / 'build/sdk')], timeout=30)
    env['TILEXR_INSTALL'] = str(install)
    env['LD_LIBRARY_PATH'] = str(install / 'lib') + ':' + str(install / 'lib64') + ':' + env.get('LD_LIBRARY_PATH', '')
    step('bench_configure', [cmake, '-S', str(source / 'tools/urma_coalesce_bench'), '-B', str(root / 'build/urma_sgl'), '-DASCEND_HOME_PATH=' + env['ASCEND_HOME_PATH'], '-DTILEXR_INSTALL=' + str(install)], timeout=60)
    step('bench_build', [cmake, '--build', str(root / 'build/urma_sgl'), '--target', 'urma_bench', '-j', '4'], timeout=240)
    artifacts = [root / 'build/urma_sgl' / name for name in ('urma_bench', 'urma_coalesce_kernel.o')]
    report['artifacts'] = []
    for path in artifacts:
        assert path.is_file() and path.stat().st_size > 0
        report['artifacts'].append({'name': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'bytes': path.stat().st_size})
    for name in ('urma_bench',):
        p = subprocess.run(['ldd', str(root / 'build/urma_sgl' / name)], env=env, capture_output=True, text=True, timeout=10)
        (logs / (name + '-ldd.log')).write_text(p.stdout + p.stderr)
        assert p.returncode == 0 and 'not found' not in p.stdout
    if SUITE=='burst':
        step('burst_dry_run',['python3',str(source/'tools/urma_coalesce_bench/run_stage_merge.py'),'--burst-ready','--build',str(root/'build/urma_sgl'),'--output',str(root/'results/burst'),'--node-index','0','--comm-ip','141.61.94.99','--dry-run'])
        matrix=[json.loads(line) for line in (logs/'burst_dry_run.log').read_text().splitlines()]
        assert len(matrix)==1 and matrix[0]['cases']==8
        report.update(base_cases=8,rounds={'warmup':10,'samples':10},suite='burst')
    else:
        step('base_dry_run', ['python3', str(source / 'tools/urma_coalesce_bench/run_dispatch.py'), '--build', str(root / 'build/urma_sgl'), '--output', str(root / 'results/base'), '--nodes', '8', '--node-index', '0', '--comm-ip', '141.61.94.99', '--directions', 'write', '--bs', '32', '64', '128', '256', '512', '1024', '--row-bytes', '5120', '5280', '10240', '--qps', '8:8', '16:8', '--batches', '8', '--mesh-transports', 'urma', 'mem', '--dry-run'])
        step('round_configuration', ['python3', '-c', 'import sys,json; sys.path.insert(0,' + repr(str(source / 'tools/urma_coalesce_bench')) + '); import run; assert run.DISPATCH_WARMUP==5 and run.DISPATCH_SAMPLES==5; print(json.dumps(dict(warmup=run.DISPATCH_WARMUP,samples=run.DISPATCH_SAMPLES)))'])
        report['rounds'] = json.loads((logs / 'round_configuration.log').read_text())
        matrix = [json.loads(line) for line in (logs / 'base_dry_run.log').read_text().splitlines()]
        report['base_cases'] = sum(len(item['cases']) for item in matrix)
        assert report['base_cases'] == 72 and len(matrix) == 2 and all(len(item['cases']) == 36 for item in matrix)
    launch_env = root / 'env.sh'
    launch_env.write_text('#!/usr/bin/env bash\nsource ' + str(setup) + '\nexport ASCEND_DRIVER_PATH=' + env['ASCEND_DRIVER_PATH'] + '\nexport TILEXR_INSTALL=' + str(install) + '\nexport LD_LIBRARY_PATH="$TILEXR_INSTALL/lib:$TILEXR_INSTALL/lib64:${LD_LIBRARY_PATH:-}"\n')
    launch = root / 'run-base.sh'
    parameters = '--nodes 8 --port 28700 --timeout 300 --scenarios clos_fullmesh --bs 32 64 128 256 512 1024 --directions write --row-bytes 5120 5280 10240 --qps 8:8 16:8 --builders single --packs 1 --batches 8 --mesh-transports urma mem'
    launch.write_text('#!/usr/bin/env bash\nset -e\nsource ' + str(launch_env) + '\n: "${NODE_INDEX:?需要节点编号0到7}"\n: "${BOOTSTRAP_IPV4:?需要首节点IPv4}"\nexec python3 ' + str(source / 'tools/urma_coalesce_bench/run_dispatch.py') + ' --build ' + str(root / 'build/urma_sgl') + ' --output ' + str(root / 'results/base') + ' --node-index "$NODE_INDEX" --comm-ip "$BOOTSTRAP_IPV4" ' + parameters + ' "$@"\n')
    launch.chmod(0o700)
    report['launchers'] = [str(launch)]
    with tarfile.open(archive) as bundle:
        for member in bundle:
            if member.isfile():
                original = bundle.extractfile(member).read()
                assert hashlib.sha256((source / member.name).read_bytes()).digest() == hashlib.sha256(original).digest()
    report['tracked_source_unchanged'] = True
    report['status'] = 'PASS'
except (AssertionError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
    report['status'] = 'FAIL'
    report['error_type'] = type(exc).__name__
    report['failure_stage'] = report.get('active_stage', 'environment')
save()
print(json.dumps(report))
'''


try:
    runtime=globals().get('TASK_RUNTIME','container');assert runtime in ('host','container')
    prefix=globals().get('TASK_ROOT_PREFIX')
    root = ((prefix or '/tmp/tilexr-native-86d5-') if runtime=='host' else '/workspace/tilexr-dispatch-86d5-') + TASK_REVISION[:12]
    if runtime=='host':
        pathlib.Path(root).mkdir(parents=True,exist_ok=True)
        shutil.copyfile(TASK_ARCHIVE,root+'/source.tar')
    else:
        subprocess.run(['docker','exec','deepep_test_zzy','mkdir','-p',root],check=True,capture_output=True,timeout=10)
        subprocess.run(['docker','cp',TASK_ARCHIVE,'deepep_test_zzy:'+root+'/source.tar'],check=True,capture_output=True,timeout=45)
    fields=dict(ROOT_PREFIX=prefix,RUNTIME=runtime,SUITE=globals().get('TASK_SUITE','dispatch'),SDK_REVISION=TASK_SDK_REVISION,
                REVISION=TASK_REVISION,ARCHIVE=root+'/source.tar',ARCHIVE_SHA256=TASK_ARCHIVE_SHA256)
    source='\n'.join(key+'='+repr(value) for key,value in fields.items())+'\n'+QUERY
    argv=[sys.executable,'-'] if runtime=='host' else ['docker','exec','-i','deepep_test_zzy','python3','-']
    p=subprocess.run(argv,input=source,capture_output=True,text=True,timeout=950)
    report=dict(probe='pod-dispatch-prepare-v1',runtime=runtime,target_exit=p.returncode,container_exit=p.returncode if runtime=='container' else None)
    if p.returncode==0:report['result']=json.loads(p.stdout)
    else:
        pathlib.Path(root,'prepare-stderr.log').write_text(p.stdout+p.stderr)
        report['error']='TARGET_PYTHON_FAILED'
except (OSError,ValueError,subprocess.TimeoutExpired,subprocess.CalledProcessError) as exc:
    report={'probe':'pod-dispatch-prepare-v1','error':type(exc).__name__}
print(json.dumps(report))
