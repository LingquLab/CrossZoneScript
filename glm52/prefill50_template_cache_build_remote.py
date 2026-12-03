"""Build the published Host template cache in a new source/build/install tree."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
BASELINE = ROOT / 'tilexr-25ea3197-build-1'
WORK = ROOT / 'tilexr-template-cache-build-1'
receipt = json.loads((ROOT / 'prefill50-20261202-1/baseline-20261203-3/launch-receipt.json').read_text())
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
assert candidate_bundle['base_revision'] == '25ea3197d3847a2f101e3e53c01bfc6b7b512a47'
assert candidate_bundle['candidate_revision'] == '7aa72f64dd0f9b6af7526295f2ff7ba73e728f53'
assert {row['path'] for row in candidate_bundle['files']} == {'src/collectives/host/collective_launcher.cpp', 'docs/specs/collectives.md'}
staged = json.loads((BASELINE / 'stage.json').read_text())
assert staged['revision'] == candidate_bundle['base_revision']
source = Path(staged['source'])
assert source.parent == BASELINE and source.is_dir()

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

baseline_binary = BASELINE / 'install-2/bin/tilexr_collective_perf'
baseline_kernel = BASELINE / 'install-2/lib64/tilexr/kernels/tilexr_allgather_urma_jetty_peers_kernel.o'
assert sha(baseline_binary) == 'b7859439485905676fee1e3101964ab77f2347d8083aa4ae14add55b2d4263fd'
assert sha(baseline_kernel) == '3f5e9b428970e781c22e24e98e2490686180d38b03b45edafb0e39bff602e1eb'
for row in candidate_bundle['files']:
    assert sha(source / row['path']) == row['base_sha256']
WORK.mkdir(mode=0o700, exist_ok=False)
state = {'status': 'RUNNING', 'kernel_launch': False, 'pid': os.getpid(), 'started_unix': time.time(), 'candidate_revision': candidate_bundle['candidate_revision'], 'steps': []}
state_path = WORK / 'status.json'

def save():
    state_path.write_text(json.dumps(state))

save()
try:
    candidate_source = WORK / 'source'
    shutil.copytree(source, candidate_source, symlinks=True, ignore=shutil.ignore_patterns('.git', '__pycache__'))
    patch = WORK / 'candidate.patch'
    patch.write_text(candidate_bundle['patch'])
    for check in (True, False):
        command = ['git', 'apply', '--no-index'] + (['--check'] if check else []) + [str(patch)]
        completed = subprocess.run(command, cwd=candidate_source, capture_output=True, timeout=20)
        assert completed.returncode == 0, 'Pinned candidate patch failed; original source untouched'
    for row in candidate_bundle['files']:
        assert sha(candidate_source / row['path']) == row['candidate_sha256']
    driver = BASELINE / 'driver-shim-2'
    assert (driver / 'kernel/inc').resolve() == Path('/usr/local/Ascend/cann-9.2.2/aarch64-linux/include/driver').resolve()
    assert (driver / 'lib64/driver').resolve() == Path('/usr/local/Ascend/driver/lib64/driver').resolve()
    install = WORK / 'install'
    build = WORK / 'build'
    environment = os.environ.copy()
    environment.update(TILEXR_SOC_NAME='Ascend950', TILEXR_CANN_VER='9.2.2', ASCEND_DRIVER_PATH=str(driver))
    setup = 'source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1\nexport LD_LIBRARY_PATH=/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH:-}\nexec "$@"'
    commands = [
        (['cmake', '-S', str(candidate_source), '-B', str(build), '-DTILEXR_BUILD_COLLECTIVES=ON', '-DTILEXR_BUILD_UNITEST=OFF', '-DTILEXR_BUILD_EP=OFF', '-DTILEXR_BUILD_TESTS=ON', '-DBUILD_TESTING=OFF', '-DCMAKE_BUILD_TYPE=Release', '-DASCEND_DRIVER_PATH=' + str(driver), '-DCMAKE_INSTALL_PREFIX=' + str(install)], 90),
        (['cmake', '--build', str(build), '-j4'], 900),
        (['cmake', '--install', str(build)], 180),
    ]
    with (WORK / 'build.log').open('wb') as log:
        for command, timeout in commands:
            completed = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', setup, 'bash', *command], env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
            state['steps'].append({'command': command[:2], 'exit': completed.returncode})
            save()
            assert completed.returncode == 0, 'Candidate build failed; inspect saved build log'
    # This candidate changes only Host code. Keep exactly the qualified kernel image.
    retained_kernel = install / 'lib64/tilexr/kernels/tilexr_allgather_urma_jetty_peers_kernel.o'
    assert retained_kernel.is_file()
    shutil.copy2(baseline_kernel, retained_kernel)
    binary = install / 'bin/tilexr_collective_perf'
    library = install / 'lib64/libtilexr-collectives.so'
    assert binary.is_file() and library.is_file()
    state.update(status='PASS', install=str(install), binary_sha256=sha(binary), library_sha256=sha(library), kernel_sha256=sha(retained_kernel), pinned_kernel_reused=True, candidate_source_hashes_verified=True)
except Exception as error:
    state.update(status='FAIL', error_class=type(error).__name__)
    raise
finally:
    state['finished_unix'] = time.time()
    state['baseline_source_unchanged'] = all(sha(source / row['path']) == row['base_sha256'] for row in candidate_bundle['files'])
    state['baseline_binary_unchanged'] = sha(baseline_binary) == 'b7859439485905676fee1e3101964ab77f2347d8083aa4ae14add55b2d4263fd'
    save()
assert state['baseline_source_unchanged'] and state['baseline_binary_unchanged']
print(json.dumps(state))
