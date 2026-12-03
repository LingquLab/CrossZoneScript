"""在独立目录展开固定源码并构建 core 和现有 memory demo，不启动 NPU 测试。"""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import traceback

ARCHIVE_BASE64 = ""


def main(args):
    root = Path('/home/c00996840/ai/TileXR/validation/c9791fa9-c47b-4bfc-85f4-4493217b2fbe') / args['run_id']
    root.mkdir(parents=True, exist_ok=False)
    result = {'status': 'FAIL', 'phase': 'build', 'root': str(root), 'revision': args['revision'],
              'source_archive_sha256': args['source_archive_sha256'],
              'submodule_revisions': args['submodule_revisions'], 'npu_workloads_started': False}
    try:
        blob = base64.b64decode(ARCHIVE_BASE64)
        assert hashlib.sha256(blob).hexdigest() == args['source_archive_sha256']
        (root / 'source.tar.gz').write_bytes(blob)
        source = root / 'source'
        source.mkdir()
        with tarfile.open(fileobj=io.BytesIO(blob), mode='r:gz') as archive:
            for member in archive:
                destination = source / member.name
                assert destination.resolve().is_relative_to(source.resolve())
                assert member.isfile() or member.isdir()
                if member.isdir():
                    destination.mkdir(parents=True, exist_ok=True)
                else:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(archive.extractfile(member).read())
                    destination.chmod(member.mode & 0o777)
        (root / 'source-identity.json').write_text(json.dumps(result, indent=2))
        environment = subprocess.run(['bash', '-c', 'source /usr/local/Ascend/cann/set_env.sh >/dev/null && env -0'],
                                     capture_output=True, timeout=20, check=True).stdout
        env = {}
        for entry in environment.split(b'\0'):
            if b'=' in entry:
                key, value = entry.split(b'=', 1)
                env[os.fsdecode(key)] = os.fsdecode(value)
        cann = Path(env['ASCEND_HOME_PATH'])
        arch = os.uname().machine
        driver = Path('/usr/local/Ascend/driver')
        env['LD_LIBRARY_PATH'] = ':'.join([str(source / 'install/lib'), str(driver / 'lib64/driver'),
                                          str(driver / 'lib64/common'), str(cann / (arch + '-linux/lib64')),
                                          env.get('LD_LIBRARY_PATH', '')])
        assert '/devlib' not in env['LD_LIBRARY_PATH']
        result.update(cann=str(cann), arch=arch, driver=str(driver))
        def logged(argv, name, timeout):
            result['stage'] = name
            with (root / (name + '.log')).open('wb') as log:
                execution = subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT,
                                           env=env, cwd=source, timeout=timeout)
            if execution.returncode:
                tail = (root / (name + '.log')).read_text(errors='replace').splitlines()[-7:]
                result['diagnostic_tail'] = tail
                raise RuntimeError(name + '_exit_' + str(execution.returncode))
            result[name] = 'PASS'
        logged(['cmake', '-S', str(source), '-B', str(root / 'core-build'),
                '-DCMAKE_BUILD_TYPE=Release', '-DCMAKE_INSTALL_PREFIX=' + str(source / 'install'),
                '-DCMAKE_INSTALL_LIBDIR=lib', '-DBUILD_TESTING=OFF', '-DTILEXR_BUILD_TESTS=OFF',
                '-DTILEXR_BUILD_UNITEST=OFF', '-DTILEXR_BUILD_EP=OFF', '-DTILEXR_BUILD_RDMA=OFF'], 'core-configure', 90)
        cache = (root / 'core-build/CMakeCache.txt').read_text()
        result['ipc_access_link_declarations'] = 'TILEXR_HAVE_IPC_ACCESS_LINK:INTERNAL=1' in cache
        assert result['ipc_access_link_declarations'], 'CLOS_build_capability_missing'
        logged(['cmake', '--build', str(root / 'core-build'), '--target', 'tile-comm', '-j8'], 'core-build', 360)
        logged(['cmake', '--install', str(root / 'core-build')], 'core-install', 40)
        logged(['cmake', '-S', str(source / 'tests/memory'), '-B', str(root / 'memory-build'),
                '-DCMAKE_BUILD_TYPE=Release', '-DCMAKE_INSTALL_PREFIX=' + str(root / 'memory-install'),
                '-DTILEXR_MEMORY_DEMO_SOC_TYPE=Ascend950'], 'demo-configure', 60)
        logged(['cmake', '--build', str(root / 'memory-build'), '-j4'], 'demo-build', 240)
        logged(['cmake', '--install', str(root / 'memory-build')], 'demo-install', 30)
        artifacts = {'core': source / 'install/lib/libtile-comm.so',
                     'demo': root / 'memory-install/bin/tilexr_memory_demo',
                     'demo_kernel': root / 'memory-install/lib/libtilexr_memory_demo_kernel.so'}
        result['sha256'] = {}
        for name, path in artifacts.items():
            assert path.is_file(), 'missing_' + name
            result['sha256'][name] = hashlib.sha256(path.read_bytes()).hexdigest()
        for name in ['core', 'demo_kernel']:
            dynamic = subprocess.run(['readelf', '-d', str(artifacts[name])], capture_output=True,
                                     env=env, timeout=15, check=True).stdout.decode()
            assert not any('/devlib' in line for line in dynamic.splitlines() if 'PATH' in line)
        logged(['ldd', str(artifacts['core'])], 'core-ldd', 20)
        assert 'not found' not in (root / 'core-ldd.log').read_text()
        result['runtime_ipc_symbol'] = subprocess.run(
            ['bash', '-c', 'nm -D "$ASCEND_HOME_PATH/lib64/libascendcl.so" | grep -w aclrtIpcMemSetAttr'],
            capture_output=True, env=env, timeout=15).returncode == 0
        retained_env = {key: value for key, value in env.items() if key in {
            'PATH', 'LD_LIBRARY_PATH', 'ASCEND_HOME_PATH', 'ASCEND_OPP_PATH',
            'ASCEND_TOOLKIT_HOME', 'ASCEND_AICPU_PATH', 'PYTHONPATH'}}
        (root / 'run-env.json').write_text(json.dumps(retained_env))
        (root / 'run-env.json').chmod(0o600)
        result['status'] = 'PASS'
    except Exception as error:
        result.update(error_type=type(error).__name__, reason=str(error)[:1200])
        (root / 'failure.txt').write_text(traceback.format_exc())
    (root / 'build-result.json').write_text(json.dumps(result, indent=2))
    print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main(json.loads(base64.urlsafe_b64decode(sys.argv[1]))))
