"""Build the selected user benchmark in a private directory and inspect its native entry point."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
WORK = ROOT / 'benchmark-opt-96m16p-1'
VARIANT = 'UB_MicroBenchmark-v2-arbitrary-grain-20260916'
PROJECT = WORK / 'source' / VARIANT
SOURCE = PROJECT / 'src/runtime/aiv_urma_test_with_tilexr'
BUILD = WORK / 'build-arbitrary-1'
receipt = json.loads((ROOT / 'prefill50-20261202-1/baseline-20261203-3/launch-receipt.json').read_text())
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
assert json.loads((WORK / 'stage.json').read_text())['status'] == 'STAGED'
assert hashlib.sha256((WORK / 'source.tar.gz').read_bytes()).hexdigest() == '0ff73dd002d2aaa77cb918192ac31113fbbaebc1047e6668aa53fc5dbd5b0499'
expected = {}
with tarfile.open(WORK / 'source.tar.gz') as archive:
    for member in archive.getmembers():
        if member.isfile() and member.name.startswith(VARIANT + '/'):
            expected[member.name] = hashlib.sha256(archive.extractfile(member).read()).hexdigest()
assert expected and all(hashlib.sha256((WORK / 'source' / name).read_bytes()).hexdigest() == digest for name, digest in expected.items())
BUILD.mkdir(mode=0o700, exist_ok=False)
state = {'status': 'RUNNING', 'kernel_launch': False, 'variant': VARIANT, 'pid': os.getpid(), 'started_unix': time.time(), 'steps': []}
state_file = WORK / 'build-arbitrary-1.json'
assert not state_file.exists()

def save():
    state_file.write_text(json.dumps(state))

save()
try:
    driver = ROOT / 'tilexr-25ea3197-build-1/driver-shim-2'
    assert (driver / 'kernel/inc').is_dir() and (driver / 'lib64/driver').is_dir()
    environment = os.environ.copy()
    environment.update(BENCH_TASK_DRIVER_PATH=str(driver), TILEXR_SOC_NAME='Ascend950', TILEXR_CANN_VER='9.2.2')
    setup = 'source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\nexport ASCEND_DRIVER_PATH="$BENCH_TASK_DRIVER_PATH"\nexport LD_LIBRARY_PATH=/usr/local/Ascend/driver/lib64/driver:${LD_LIBRARY_PATH:-}\nexec "$@"'
    commands = [
        (['g++', '-O2', '-std=c++17', str(PROJECT / 'tests/arbitrary_grain_test.cpp'), '-o', str(BUILD / 'arbitrary_grain_cpu_test')], 45),
        ([str(BUILD / 'arbitrary_grain_cpu_test')], 20),
        (['cmake', '-S', str(SOURCE), '-B', str(BUILD), '-DCMAKE_BUILD_TYPE=Release'], 90),
        (['cmake', '--build', str(BUILD), '--parallel', '4'], 900),
    ]
    with (BUILD / 'build.log').open('wb') as log:
        for command, timeout in commands:
            process = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', setup, 'bash', *command], env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
            state['steps'].append({'command': command[:2], 'exit': process.returncode})
            save()
            assert process.returncode == 0, 'Benchmark build or CPU mapping check failed; inspect saved build log'
    executables = []
    for path in BUILD.rglob('*'):
        if path.is_file() and path.suffix not in ('.so', '.a', '.o') and 'CMakeFiles' not in path.relative_to(BUILD).parts and os.access(path, os.X_OK) and path.stat().st_size > 1000:
            executables.append({'path': str(path.relative_to(WORK)), 'bytes': path.stat().st_size, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    assert any(re.search(r'aiv|urma|tilexr', Path(row['path']).name, re.I) and not Path(row['path']).name.startswith('lib') for row in executables), 'Native communication benchmark executable missing'
    state.update(status='PASS', executables=executables[:12], cpu_mapping_check_passed=True)
except Exception as error:
    state.update(status='FAIL', error_class=type(error).__name__)
    raise
finally:
    state['finished_unix'] = time.time()
    state['original_staged_sources_unchanged'] = all(hashlib.sha256((WORK / 'source' / name).read_bytes()).hexdigest() == digest for name, digest in expected.items())
    save()
assert state['original_staged_sources_unchanged']
main = (SOURCE / 'opbase_test/aiv_urma_tilexr_main.cpp').read_text()
lines = main.splitlines()
entry = next(i for i, line in enumerate(lines) if re.search(r'\bint\s+main\s*\(', line))
state['native_main_selected_lines'] = [{'line': i + 1, 'text': lines[i].strip()[:260]} for i in range(entry, min(entry + 180, len(lines))) if re.search(r'argc|argv|usage|Usage|\.json', lines[i])][:8]
config = (SOURCE / 'common/config.cpp').read_text()
state['configuration_field_names'] = sorted(set(re.findall(r'"([a-z][a-z0-9_]{2,60})"', config)))[:100]
cmake = (SOURCE / 'CMakeLists.txt').read_text().splitlines()
state['cmake_selected_lines'] = [{'line': i + 1, 'text': line.strip()[:240]} for i, line in enumerate(cmake) if re.search(r'add_executable|find_library|target_link_libraries|TILEXR_ROOT|TRANSPORT_ROOT|BISHENG|SOC_VERSION', line)][:8]
readme = (SOURCE / 'README.md').read_text().splitlines()
state['alltoall_readme_selected_lines'] = [{'line': i + 1, 'text': readme[i].strip()[:240]} for i in range(276, min(318, len(readme))) if readme[i].strip()][:8]
save()
print(json.dumps(state))
