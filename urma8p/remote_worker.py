# Copyright (c) 2026 TileXR Project.
# 在独立任务目录构建固定候选并返回产物身份；不运行 NPU 测试、不修改系统安装。
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tarfile

args = json.loads(sys.argv[1])
root = Path(args['root'])
revision = args['revision']
assert root.name == 'urma8p-' + revision[:12] and root.parent.name == 'clock'

def emit(**fields):
    print(json.dumps(dict(task='urma8p', revision=revision, **fields), ensure_ascii=False), flush=True)

def execute(script, label, timeout):
    log = root / (label + '.log')
    with log.open('w') as stream:
        process = subprocess.Popen(['bash', '-s'], stdin=subprocess.PIPE, stdout=stream,
                                   stderr=subprocess.STDOUT, text=True, start_new_session=True)
        try:
            process.communicate(script, timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)
            emit(stage=label, status='TIMEOUT', log=str(log))
            raise SystemExit(1)
    if process.returncode:
        lines = log.read_text(errors='replace').splitlines()
        errors = [line[:500] for line in lines if any(t in line.lower() for t in
                  ('error:', 'fatal error', 'cmake error', 'undefined reference', 'not found', 'failed'))]
        emit(stage=label, status='FAIL', exit_code=process.returncode, errors=errors[-10:], log=str(log))
        raise SystemExit(1)
    emit(stage=label, status='PASS', log=str(log))

if args['action'] == 'inspect_environment':
    roots = [Path('/home/ma-user/work'), Path('/home/ma-user/modelarts/user-job-dir/clock'),
             Path('/root/ascend'), Path('/usr/local/Ascend'), Path('/opt')]
    found = []
    for directory in roots:
        if not directory.is_dir():
            continue
        visited = 0
        for base, dirs, files in os.walk(directory):
            depth = len(Path(base).relative_to(directory).parts)
            dirs[:] = [d for d in dirs if not d.startswith('.') and d not in
                       ('source', 'build', 'candidate', 'site-packages', 'node_modules', 'include', '__pycache__')]
            if depth >= 6:
                dirs[:] = []
            for name in files:
                visited += 1
                lower = name.lower()
                binary = name in ('alltoall_test', 'all_reduce_test', 'mpirun', 'mpiexec')
                record = ('hccl' in lower or 'qualification' in lower or 'alltoall' in lower) and Path(name).suffix.lower() in ('.log', '.json', '.md')
                if (binary or record) and len(found) < 50:
                    found.append(dict(path=str(Path(base)/name), kind='binary' if binary else 'possible_record'))
            if visited >= 10000:
                break
    cache = root/'build/CMakeCache.txt'
    features = []
    if cache.exists():
        for line in cache.read_text().splitlines():
            if line.startswith('TILEXR_') and ('UDMA' in line or 'SDMA' in line) and line.rsplit('=',1)[-1] in ('0','1','ON','OFF','TRUE','FALSE'):
                features.append(line)
    result = subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15)
    emit(stage='environment_discovery', diagnostic_completed=True,
         possible_qualification_and_tools=found, build_features=features,
         device_query_exit=result.returncode,
         device_summary=[line for line in result.stdout.splitlines() if 'Ascend950' in line or 'No running processes' in line])
    raise SystemExit(0)

if args['action'] == 'inspect_build':
    log = root / 'build.log'
    lines = log.read_text(errors='replace').splitlines() if log.exists() else []
    errors = [line[:500] for line in lines if any(t in line.lower() for t in
              ('error:', 'fatal error', 'cmake error', 'undefined reference', 'not found', 'failed'))]
    emit(stage='saved_build_diagnostic', diagnostic_completed=True,
         log_exists=log.exists(), errors=errors[-10:],
         manifest_exists=(root/'build-manifest.json').exists())
    raise SystemExit(0)

assert args['action'] == 'build'
archive = root / 'candidate.tar.gz'
assert hashlib.sha256(archive.read_bytes()).hexdigest() == args['archive_sha256']
source = root / 'source'
source.mkdir()
with tarfile.open(archive) as package:
    for member in package.getmembers():
        assert not Path(member.name).is_absolute() and '..' not in Path(member.name).parts
    package.extractall(source)
build_script = r'''set -eo pipefail
cd "$TASK_ROOT/source"
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export ASCEND_HOME_PATH=/usr/local/Ascend/ascend-toolkit/latest
export PATH="$ASCEND_HOME_PATH/tools/bisheng_compiler/bin:$ASCEND_HOME_PATH/compiler/ccec_compiler/bin:$PATH"
source scripts/common_env.sh
cmake -S . -B "$TASK_ROOT/build" -DCMAKE_BUILD_TYPE=Release \
 -DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF \
 -DTILEXR_BUILD_TESTS=ON -DBUILD_TESTING=ON \
 -DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950DT -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950DT \
 -DTILEXR_COLLECTIVES_ENABLE_PROFILING=OFF
cmake --build "$TASK_ROOT/build" --target test_urma_fullmesh8 --parallel 8
'''
execute('export TASK_ROOT=' + str(root) + '\n' + build_script, 'build', args.get('timeout', 720))
files = [root/'build/tests/collectives/test_urma_fullmesh8',
         root/'build/src/collectives/libtilexr-collectives.so',
         root/'build/src/collectives/tilexr/kernels/tilexr_alltoall_urma_fullmesh8_kernel.o',
         root/'build/src/comm/libtile-comm.so',
         root/'build/src/diagnostics/libtilexr-diagnostics.so']
artifacts = []
for path in files:
    assert path.is_file(), str(path)
    artifacts.append(dict(path=str(path), bytes=path.stat().st_size,
                          sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
manifest = dict(revision=revision, source_archive_sha256=args['archive_sha256'], artifacts=artifacts)
(root/'build-manifest.json').write_text(json.dumps(manifest, indent=2))
emit(stage='artifacts', status='PASS', root=str(root), artifacts=artifacts)
