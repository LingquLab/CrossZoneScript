"""Task-scoped container build/deployment; input is a pinned source archive."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tarfile
import sys
import zipfile

PYTHON = '/usr/local/python3.12.13/bin/python'
SHARE = Path('/mnt/share/ep64-flash-region-x/artifacts-allgather')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_logged(command, log, timeout):
    with log.open('w') as stream:
        p = subprocess.Popen(['bash', '-lc', command], stdout=stream,
                             stderr=subprocess.STDOUT, start_new_session=True)
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
            raise
    if p.returncode:
        raise RuntimeError(f'Command exit {p.returncode}; log={log}')


def setup():
    return '\n'.join([
        'set -e', 'source /usr/local/Ascend/cann/set_env.sh',
        'unset PYTHONHOME PYTHONPATH DG_JIT_CACHE_DIR DJ_JIT_CACHE_DIR',
        'export LD_LIBRARY_PATH=/usr/local/python3.12.13/lib/python3.12/site-packages/torch/lib:/usr/local/python3.12.13/lib/python3.12/site-packages/torch_npu/lib:${LD_LIBRARY_PATH:-}',
    ]) + '\n'


def unpack(data, destination):
    destination.mkdir(parents=True, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(destination, filter='data')


def build(manifest):
    sha = manifest['candidate_commit']
    artifact = SHARE / sha
    artifact.mkdir(parents=True, exist_ok=False)
    data = sys.stdin.buffer.read()
    assert hashlib.sha256(data).hexdigest() == manifest['archive_sha256']
    (artifact / 'candidate-src.tgz').write_bytes(data)
    source = Path('/deepep-test/allgather-build') / sha
    unpack(data, source)
    shutil.copytree('/deepep-test/ds-e0-build/D1/shim_compat', source / 'shim_compat')
    script = source / 'setup.py'
    original = script.read_text()
    patched = original.replace('build_include_dirs = [\n',
                               "build_include_dirs = [\n    os.path.join(current_dir, 'shim_compat'),\n", 1)
    assert patched != original
    script.write_text(patched)
    header = source / 'csrc/apis/aclnn.hpp'
    original = header.read_text()
    patched = original.replace('t_a, t_d, nullptr, zero, false, "full", &ws_size, &executor',
                               't_a, t_d, nullptr, zero, false, "full", 0, &ws_size, &executor', 1)
    assert patched != original
    header.write_text(patched)
    manifest['compatibility_changes'] = ['shim_compat include/format', 'CANN 9.3 SYRK cubeMathType=0']
    (artifact / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    command = setup() + f'cd {source}\n{PYTHON} tests/test_mega_moe_route_allgather_cpu.py\n'
    run_logged(command, artifact / 'packing-cpu-tests.log', 120)
    text = (artifact / 'packing-cpu-tests.log').read_text()
    assert 'Ran 5 tests' in text and 'skipped=' not in text and '\nOK' in text
    command = setup() + '\n'.join([
        'export DG_SKIP_BUILD=0 DG_USE_LOCAL_VERSION=0', f'cd {source}',
        f'{PYTHON} -m pip wheel -v --no-build-isolation --no-deps . -w {artifact}',
    ])
    run_logged(command, artifact / 'build.log', 900)
    wheels = list(artifact.glob('deep_gemm-*.whl'))
    assert len(wheels) == 1
    manifest.update(wheel=wheels[0].name, wheel_sha256=digest(wheels[0]))
    with zipfile.ZipFile(wheels[0]) as wheel:
        names = [n for n in wheel.namelist() if n.startswith('deep_gemm/') and
                 (n.endswith('.so') or n.endswith('.py') or n.endswith('.hpp'))]
        manifest['runtime_hashes'] = {n.removeprefix('deep_gemm/'): hashlib.sha256(wheel.read(n)).hexdigest()
                                      for n in names}
    (artifact / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    return dict(ok=True, candidate_commit=sha, artifact_directory=str(artifact),
                wheel=manifest['wheel'], wheel_sha256=manifest['wheel_sha256'],
                packing_cpu_tests=5, build_log=str(artifact / 'build.log'))


def deploy(sha):
    artifact = SHARE / sha
    manifest = json.loads((artifact / 'manifest.json').read_text())
    wheel = artifact / manifest['wheel']
    assert digest(wheel) == manifest['wheel_sha256']
    source = Path('/deepep-test/allgather-src') / sha
    data = (artifact / 'candidate-src.tgz').read_bytes()
    assert hashlib.sha256(data).hexdigest() == manifest['archive_sha256']
    unpack(data, source)
    venv = Path('/deepep-test/route-allgather-env') / sha
    assert not venv.exists()
    command = setup() + '\n'.join([
        f'{PYTHON} -m venv --system-site-packages {venv}',
        f'{venv}/bin/python -m pip install --no-index --no-deps --force-reinstall {wheel}',
    ])
    run_logged(command, source / 'install.log', 180)
    return dict(ok=True, candidate_commit=sha, source=str(source), python=str(venv / 'bin/python'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('build', 'deploy'))
    parser.add_argument('payload')
    args = parser.parse_args()
    try:
        result = build(json.loads(args.payload)) if args.action == 'build' else deploy(args.payload)
        print(json.dumps(result))
    except Exception as error:
        print(json.dumps(dict(ok=False, reason=type(error).__name__, detail=str(error)[:300])))
        sys.exit(1)
