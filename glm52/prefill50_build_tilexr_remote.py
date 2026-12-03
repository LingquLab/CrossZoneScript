"""Build the pinned multi-Jetty implementation without launching NPU work."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
RUN = ROOT / 'prefill50-20261202-1/baseline-20261203-3'
WORK = ROOT / 'tilexr-25ea3197-build-1'
ARCHIVE = Path('/home/ma-user/work/GLM/sources/prefill50-tilexr-25ea3197.tar.gz')
REVISION = '25ea3197d3847a2f101e3e53c01bfc6b7b512a47'
ARCHIVE_SHA = 'f1b72b33246f571b2a952aa8ba2fcb1af2049bfecec3a2087f9db588045cb77d'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage():
    WORK.mkdir(exist_ok=False)
    ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    assert sha(ARCHIVE) == ARCHIVE_SHA
    expected_root = 'tilexr-' + REVISION
    with tarfile.open(ARCHIVE) as archive:
        members = archive.getmembers()
        assert all(Path(item.name).parts[0] == expected_root and '..' not in Path(item.name).parts
                   for item in members)
        archive.extractall(WORK, filter='data')
    source = WORK / expected_root
    assert (source / 'src/collectives/kernels/tilexr_allgather_urma_jetty_peers_kernel.cpp').is_file()
    vendors = [
        ('spdlog', 'd5275e3343c4dca4feb9fa772199181509f2a657',
         'd60f208442d455324c375cd5c93095dfd39f7d3a97b906d6540862e5cdaa10fa'),
        ('picojson', '25fc213cca61ea22b3c2e4db8def9927562ba5f7',
         'a4bdb17ce9511d6b6abecae0cb031ecaee5574242f2b0e8c4d8d1f60919c9860')]
    for name, revision, digest in vendors:
        package = ARCHIVE.parent / ('prefill50-' + name + '-' + revision[:8] + '.tar.gz')
        assert sha(package) == digest
        prefix = name + '-' + revision
        unpack = WORK / ('vendor-' + name)
        with tarfile.open(package) as archive:
            assert all(Path(item.name).parts[0] == prefix and '..' not in Path(item.name).parts
                       for item in archive.getmembers())
            archive.extractall(unpack, filter='data')
        shutil.copytree(unpack / prefix, source / '3rdparty' / name, dirs_exist_ok=True)
    assert (source / '3rdparty/spdlog/include/spdlog/spdlog.h').is_file()
    state = dict(status='STAGED', revision=REVISION, source=str(source),
                 archive_sha256=ARCHIVE_SHA, vendor_revisions={name: revision for name, revision, digest in vendors}, kernel_launch=False)
    (WORK / 'stage.json').write_text(json.dumps(state))
    return state


def readable_directory(path):
    try:
        return path.is_dir() and os.access(path, os.R_OK | os.X_OK)
    except OSError:
        return False


def build(attempt=1):
    assert attempt in (1, 2)
    state = json.loads((WORK / 'stage.json').read_text())
    assert state['status'] == 'STAGED' and sha(ARCHIVE) == ARCHIVE_SHA
    receipt = WORK / ('build-receipt.json' if attempt == 1 else 'build-receipt-2.json')
    assert not receipt.exists(), 'Build already attempted; inspect before retry'
    receipt.write_text(json.dumps(dict(pid=os.getpid(), attempt=attempt, started_unix=time.time())))
    build_dir = WORK / ('build' if attempt == 1 else 'build-2')
    install = WORK / ('install' if attempt == 1 else 'install-2')
    build_log = WORK / ('build.log' if attempt == 1 else 'build-2.log')
    cann = Path('/usr/local/Ascend/cann-9.2.2')
    driver = Path('/usr/local/Ascend/driver')
    if not readable_directory(driver / 'kernel/inc'):
        headers = cann / 'aarch64-linux/include/driver'
        assert readable_directory(headers), 'Driver headers unavailable'
        shim = WORK / ('driver-shim' if attempt == 1 else 'driver-shim-2')
        (shim / 'kernel').mkdir(parents=True)
        (shim / 'kernel/inc').symlink_to(headers, target_is_directory=True)
        (shim / 'lib64').mkdir()
        (shim / 'lib64/driver').symlink_to(driver / 'lib64/driver', target_is_directory=True)
        driver = shim
    env = os.environ.copy()
    env.update(TILEXR_SOC_NAME='Ascend950', TILEXR_CANN_VER='9.2.2', ASCEND_DRIVER_PATH=str(driver))
    setup = 'source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1\nexport LD_LIBRARY_PATH=/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH:-}\nexec "$@"'
    steps = [
        ['cmake', '-S', state['source'], '-B', str(build_dir),
         '-DTILEXR_BUILD_COLLECTIVES=ON', '-DTILEXR_BUILD_UNITEST=OFF', '-DTILEXR_BUILD_EP=OFF',
         '-DTILEXR_BUILD_TESTS=ON', '-DBUILD_TESTING=OFF', '-DCMAKE_BUILD_TYPE=Release',
         '-DASCEND_DRIVER_PATH=' + str(driver),
         '-DCMAKE_INSTALL_PREFIX=' + str(install)],
        ['cmake', '--build', str(build_dir), '-j4'],
        ['cmake', '--install', str(build_dir)]]
    exits = []
    with build_log.open('wb') as log:
        for command in steps:
            process = subprocess.run(['/bin/bash', '-c', setup, 'bash', *command],
                                     env=env, stdout=log, stderr=subprocess.STDOUT, timeout=900)
            exits.append(process.returncode)
            if process.returncode:
                break
    binary = install / 'bin/tilexr_collective_perf'
    kernels = list(install.rglob('*allgather*jetty*'))
    compiled = [path for path in kernels if path.suffix in ('.o', '.bin') and path.stat().st_size > 0]
    state.update(status='PASS' if exits == [0, 0, 0] and binary.is_file() and compiled else 'FAIL',
                 step_exit_codes=exits, installed_binary=str(binary), kernel_launch=False,
                 attempt=attempt, selected_driver_path=str(driver),
                 kernels=[dict(path=str(p), bytes=p.stat().st_size, sha256=sha(p))
                          for p in kernels if p.is_file()][:4])
    if binary.is_file():
        state['binary_sha256'] = sha(binary)
    lines = build_log.read_text(errors='replace').splitlines()
    state['build_error_lines'] = [line[:500] for line in lines
                                  if 'error:' in line.lower() or 'cmake error' in line.lower()][-5:]
    (WORK / ('result.json' if attempt == 1 else 'result-2.json')).write_text(json.dumps(state))
    return state


def main():
    receipt = json.loads((RUN / 'launch-receipt.json').read_text())
    assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
    assert sys.argv[1] in ('stage', 'build', 'build2')
    result = stage() if sys.argv[1] == 'stage' else build(2 if sys.argv[1] == 'build2' else 1)
    progress = []
    for path in sorted((RUN / 'parallel-export-1').glob('PROF_*/mindstudio_profiler_log/collection_device_*.log'))[:2]:
        with path.open('rb') as stream:
            stream.seek(max(0, path.stat().st_size - 18000))
            lines = stream.read().decode(errors='replace').splitlines()
        progress.append(dict(profile=path.parent.parent.name, mtime=path.stat().st_mtime,
                             messages=[line[:400] for line in lines[-3:]]))
    result['parser_progress'] = progress
    print(json.dumps(result))


if __name__ == '__main__':
    main()
