"""Build and run the approved Host-only probe on .86, preserving each phase."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile

SHA = 'c8cda59a7ffa768cb607452fa5168997f4a24341'
BASE = Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/urma-connect-' + SHA[:12])
PKG = Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/cann930-dcd2752/.venv-repeat19/lib/python3.11/site-packages/deep_ep')
CANN = Path('/usr/local/Ascend/cann-9.3.0')
SDK_SHA = 'b41a8fa560b03ddfd9001052cd6002c6a28de809'
LIB_SHA = '559a9a32d761a2ffaf6d1d87515668bd971e798dc98e034dcc93227a33590eb8'


def emit(value):
    print(json.dumps(value), flush=True)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(name, value):
    (BASE / (name + '.json')).write_text(json.dumps(value, indent=2))


def step(argv, label, timeout, env=None):
    with (BASE / (label + '.stdout')).open('wb') as out, (BASE / (label + '.stderr')).open('wb') as err:
        completed = subprocess.run(argv, stdout=out, stderr=err, timeout=timeout, env=env)
    save(label, {'command': argv, 'exit_code': completed.returncode})
    assert completed.returncode == 0, label + ' failed; inspect saved logs without replay'
    return (BASE / (label + '.stdout')).read_text(errors='replace')


def build():
    assert not (BASE / 'build-result.json').exists(), 'build receipt exists; inspect before repeating'
    manifest = json.loads((BASE / 'input.json').read_text())
    assert manifest['revision'] == SHA and digest(BASE / 'source.tar') == manifest['source_sha256']
    source = BASE / 'source'
    source.mkdir(exist_ok=False)
    with tarfile.open(BASE / 'source.tar') as archive:
        for member in archive.getmembers():
            assert not Path(member.name).is_absolute() and '..' not in Path(member.name).parts
            assert member.isdir() or member.isfile()
        archive.extractall(source)
    info = json.loads((PKG / '_build_info.json').read_text())
    assert info['shmem']['revision'] == SDK_SHA and info['cann']['version'] == '9.3.0'
    include = PKG / '_kernel_src/shmem/include'
    assert (include / 'host/init/shmem_host_init.h').is_file()
    libraries = list(PKG.rglob('libshmem.so'))
    assert len(libraries) == 1, 'missing or ambiguous packaged SHMEM library'
    library = libraries[0]
    assert digest(library) == LIB_SHA
    env = dict(os.environ)
    env['LD_LIBRARY_PATH'] = ':'.join([str(library.parent), str(CANN / 'lib64'), '/usr/local/Ascend/driver/lib64/driver', env.get('LD_LIBRARY_PATH', '')])
    build_dir = BASE / 'build'
    step(['cmake', '-S', str(source / 'tools/urma_connect'), '-B', str(build_dir),
          '-DCANN_ROOT=' + str(CANN), '-DSHMEM_INCLUDE_DIR=' + str(include),
          '-DSHMEM_LIBRARY=' + str(library)], 'configure', 60, env)
    step(['cmake', '--build', str(build_dir), '-j4'], 'compile', 120, env)
    binary = build_dir / 'urma_connect_probe'
    undefined = step(['nm', '-u', '-C', str(binary)], 'undefined', 20, env)
    forbidden = [line.strip() for line in undefined.splitlines() if re.search(r'(KernelLaunch|LaunchKernel|aclshmem.*(?:barrier|put|getmem|quiet|notify))', line)]
    assert not forbidden, 'probe references prohibited data-plane or launch APIs'
    linkage = step(['ldd', str(binary)], 'linkage', 20, env)
    assert 'not found' not in linkage
    assert str(library) in linkage and str(CANN) in linkage
    step(['/usr/bin/python3', str(source / 'tools/urma_connect/run.py'), '--help'], 'launcher-help', 20, env)
    result = {'host': '90.90.93.86', 'revision': SHA, 'built': True,
              'base': str(BASE), 'binary': str(binary), 'binary_sha256': digest(binary),
              'shmem_revision': SDK_SHA, 'shmem_library': str(library), 'shmem_sha256': digest(library),
              'shmem_include': str(include), 'cann': '9.3.0',
              'host_api_symbols': [line.strip() for line in undefined.splitlines() if re.search(r'\b(?:acl|Hcomm)', line)],
              'device_initialization_run': False, 'device_kernel_build': False,
              'library_dir': str(library.parent)}
    save('build-result', result)
    emit(result)


def connect():
    build = json.loads((BASE / 'build-result.json').read_text())
    assert build['revision'] == SHA and digest(Path(build['binary'])) == build['binary_sha256']
    assert not (BASE / 'connect-receipt.json').exists() and not (BASE / 'results').exists(), 'attempt already exists'
    inventory = {'version': 1, 'defaults': {'devices': list(range(16))},
                 'environments': [{'name': 'urma-local16', 'ssh': 'local'}]}
    save('env_list', inventory)
    checker = subprocess.run(['/usr/bin/python3', str(BASE / 'ops/npu_status.py'), str(BASE / 'env_list.json')],
                             capture_output=True, text=True, timeout=40)
    (BASE / 'occupancy.stdout').write_text(checker.stdout)
    (BASE / 'occupancy.stderr').write_text(checker.stderr)
    occupancy = json.loads(checker.stdout)
    status = {'occupancy_exit': checker.returncode, 'safe_to_use': occupancy.get('safe_to_use'),
              'summary': occupancy.get('summary'), 'checked_at': occupancy.get('checked_at')}
    save('occupancy-result', status)
    emit(status)
    assert checker.returncode == 0 and status['safe_to_use'], 'busy/unknown devices; no initialization launched'
    env = dict(os.environ)
    for key in ('ASCEND_RT_VISIBLE_DEVICES', 'ASCEND_VISIBLE_DEVICES'):
        env.pop(key, None)
    env['LD_LIBRARY_PATH'] = ':'.join([build['library_dir'], str(CANN / 'lib64'), '/usr/local/Ascend/driver/lib64/driver', env.get('LD_LIBRARY_PATH', '')])
    command = ['/usr/bin/python3', str(BASE / 'source/tools/urma_connect/run.py'),
               '--binary', build['binary'], '--output', str(BASE / 'results'),
               '--devices', ','.join(map(str, range(16))), '--port', '19291', '--timeout', '120', '--heap-mib', '32']
    save('connect-receipt', {'revision': SHA, 'host': '90.90.93.86', 'command': command,
                             'mode': 'initialization_and_connections_only', 'no_application_kernel': True,
                             'no_test_data': True})
    step(command, 'connect', 180, env)
    summary = json.loads((BASE / 'results/summary.json').read_text())
    emit(summary)
    assert summary['passed'] and summary['world'] == 16


def read():
    for name in ('build-result', 'occupancy-result', 'connect-receipt', 'configure', 'compile', 'connect'):
        path = BASE / (name + '.json')
        if path.exists():
            emit({'record': name, 'content': json.loads(path.read_text())})
    summary = BASE / 'results/summary.json'
    if summary.exists():
        emit({'record': 'summary', 'content': json.loads(summary.read_text())})
    for label in ('configure', 'compile', 'connect'):
        path = BASE / (label + '.stderr')
        if path.exists() and path.stat().st_size:
            emit({'log': path.name, 'bytes': path.stat().st_size, 'tail': path.read_text(errors='replace').splitlines()[-12:]})
    for rank in (0, 1, 15):
        path = BASE / ('results/rank' + str(rank) + '.stderr')
        if path.exists() and path.stat().st_size:
            lines = path.read_text(errors='replace').splitlines()
            relevant = [line[:1000] for line in lines if re.search(r'(ERROR|failed|fail|not support)', line, re.I)]
            emit({'log': path.name, 'bytes': path.stat().st_size, 'errors': relevant[:8], 'tail': [line[:700] for line in lines[-3:]]})


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('build', 'connect', 'read'))
    {'build': build, 'connect': connect, 'read': read}[parser.parse_args().mode]()
