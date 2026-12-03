"""Extract a verified green Git snapshot and compile only its quant/MTE target."""
import hashlib
import io
import json
import pathlib
import re
import shlex
import subprocess
import sys
import tarfile

ROOT = pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-v1')
CANN = pathlib.Path('/usr/local/Ascend/cann-9.3.0')
SHA = 'a482452e0d3374bf935cb5786ac04123d7547e23'


def main():
    data = sys.stdin.buffer.read()
    assert hashlib.sha256(data).hexdigest() == ARCHIVE_SHA256
    ROOT.mkdir(parents=True, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        for member in archive.getmembers():
            path = pathlib.PurePosixPath(member.name)
            assert not path.is_absolute() and '..' not in path.parts
            assert member.isfile() or member.isdir() or member.issym()
            if member.issym():
                target = (ROOT / member.name).parent / member.linkname
                assert target.resolve().is_relative_to(ROOT.resolve())
        archive.extractall(ROOT)
    manifest = json.loads((ROOT / 'source-manifest.json').read_text())
    assert manifest['sha'] == SHA
    source = ROOT / 'source'
    view = ROOT / 'cann-view'
    view.mkdir()
    (view / 'cann').symlink_to(CANN, target_is_directory=True)
    status = {'status': 'PREPARING', 'host': '90.90.93.81', 'sha': SHA,
              'root': str(ROOT), 'source': str(source), 'cann_root': str(CANN),
              'cann_version': '9.3.0', 'cann_9_1_validated': False,
              'npu_launch': False, 'commands': [], 'artifacts': []}
    receipt = ROOT / 'build-result.json'

    def save():
        receipt.write_text(json.dumps(status, indent=2))

    prefix = ('set -eo pipefail\nexport TILEXR_CANN_HOME=' + shlex.quote(str(view)) +
              '\nexport ASCEND_HOME_PATH=' + shlex.quote(str(CANN)) +
              '\nexport ASCEND_DRIVER_PATH=/usr/local/Ascend/driver\n' +
              'source scripts/common_env.sh\n')

    def run(stage, command, timeout):
        status['stage'] = stage
        save()
        log = ROOT / (stage + '.log')
        try:
            with log.open('wb') as stream:
                process = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', prefix + command],
                                         cwd=source, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout)
            code = process.returncode
        except subprocess.TimeoutExpired:
            code = 124
        status['commands'].append({'stage': stage, 'command': command, 'exit_code': code, 'log': str(log)})
        save()
        if code:
            lines = log.read_text(errors='replace').splitlines()
            indices = [i for i, line in enumerate(lines) if re.search(
                r'fatal error:|error:|CMake Error|undefined reference|No rule to make target', line)]
            first = indices[0] if indices else max(0, len(lines) - 3)
            status['first_error'] = [line[:260] for line in lines[first:first + 4]]
            status['compile_errors'] = [line[:300] for line in lines if re.search(
                r'fatal error:|error:|CMake Error|undefined reference', line)][:6]
            raise RuntimeError(stage + ' exited ' + str(code))

    protected = [source / p for p in ['CMakeLists.txt', 'src/ep/CMakeLists.txt',
                 'src/ep/kernels/tilexr_ep_quant_mte_ablation.cpp',
                 'src/ep/kernels/tilexr_ep_quant_mte_ablation_host.cpp']]
    before = {str(p.relative_to(source)): hashlib.sha256(p.read_bytes()).hexdigest() for p in protected}
    try:
        run('toolchain', 'command -v bisheng\nbisheng --version\ncmake --version\ng++ --version', 40)
        lines = (ROOT / 'toolchain.log').read_text(errors='replace').splitlines()
        status['compiler_version'] = [line for line in lines if 'clang version' in line or 'g++ (' in line][:2]
        run('configure', 'cmake -S . -B build-quant-ablation -DTILEXR_BUILD_EP=ON -DTILEXR_BUILD_QUANT_MTE_ABLATION=ON', 240)
        run('build', 'cmake --build build-quant-ablation --target tilexr_quant_mte_ablation -j8', 1200)
        for name in ['tilexr_quant_mte_ablation', 'tilexr_ep_quant_mte_ablation.o']:
            artifact = source / 'build-quant-ablation/src/ep' / name
            assert artifact.is_file(), 'Missing requested artifact: ' + name
            status['artifacts'].append({'path': str(artifact), 'bytes': artifact.stat().st_size,
                                        'sha256': hashlib.sha256(artifact.read_bytes()).hexdigest()})
        status['status'] = 'BUILD_PASS'
    except Exception as exc:
        status.update(status='BUILD_FAILED', error=type(exc).__name__ + ': ' + str(exc)[:200])
    after = {str(p.relative_to(source)): hashlib.sha256(p.read_bytes()).hexdigest() for p in protected}
    status['candidate_source_unchanged'] = before == after
    assert before == after, 'Candidate source changed during build'
    save()
    print(json.dumps(status))


if __name__ == '__main__':
    main()
