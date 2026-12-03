"""Build the EP16 shared-QP candidate without device initialization or execution."""
import hashlib
import json
import pathlib
import subprocess
import sys
import tarfile

base = pathlib.Path(sys.argv[1])
manifest = json.loads((base / 'inputs.json').read_text())
logs = base / 'logs'
logs.mkdir()

def step(argv, label, timeout=300):
    result = subprocess.run([str(x) for x in argv], capture_output=True, timeout=timeout)
    (logs / (label + '.stdout')).write_bytes(result.stdout)
    (logs / (label + '.stderr')).write_bytes(result.stderr)
    record = {'stage': label, 'exit_code': result.returncode}
    (logs / (label + '.json')).write_text(json.dumps(record))
    print(json.dumps(record), flush=True)
    if result.returncode:
        print(json.dumps({'stage': label, 'tail': (result.stdout + result.stderr).decode(errors='replace')[-14000:]}), flush=True)
        raise SystemExit(result.returncode)

assert not (base / 'source').exists(), 'existing extraction; inspect before replay'
for entry in manifest['archives']:
    archive = base / entry['file']
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == entry['sha256']
    destination = base / 'source' if entry['name'] == 'source' else base / 'source/3rdparty' / entry['name']
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as packed:
        # Only archives produced from the pinned Git trees are accepted above.
        packed.extractall(destination)
source = base / 'source'
install = base / 'runtime-install'
step(['cmake', '-S', source, '-B', base/'runtime-build', '-DCMAKE_BUILD_TYPE=Release',
      '-DCMAKE_INSTALL_PREFIX='+str(install), '-DBUILD_TESTING=OFF', '-DTILEXR_BUILD_UNITEST=OFF',
      '-DTILEXR_BUILD_TESTS=OFF', '-DTILEXR_BUILD_CHECKER=OFF'], 'runtime-configure')
step(['cmake', '--build', base/'runtime-build', '-j4'], 'runtime-build', 600)
step(['cmake', '--install', base/'runtime-build'], 'runtime-install')
step(['cmake', '-S', source/'dispatch/dispatch-release', '-B', base/'dispatch-build',
      '-DCMAKE_BUILD_TYPE=Release', '-DTILEXR_INSTALL='+str(install), '-DUBX_BUILD_ASCEND=ON',
      '-DUBX_BUILD_HARDWARE_TESTS=ON', '-DUBX_EP_SIZE=16', '-DUBX_RDMA_DEBUG=OFF', '-DBUILD_TESTING=OFF'],
     'dispatch-configure')
step(['cmake', '--build', base/'dispatch-build', '--target', 'ubx_ep16_first_hop', '-j4'],
     'dispatch-build', 600)
artifacts = []
for path in [install/'lib/libtile-comm.so', *[base/'dispatch-build'/name for name in
              ('ubx_dispatch_ep16.o', 'ubx_dispatch_round_barrier.o', 'libubx_dispatch_host.so', 'ubx_ep16_first_hop')]]:
    assert path.is_file(), str(path)
    artifacts.append({'path': str(path), 'bytes': path.stat().st_size,
                      'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
report = {'revision': manifest['revision'], 'host': '90.90.93.86', 'compiled': True,
          'cann': pathlib.Path('/usr/local/Ascend/cann-9.3.0/compiler/version.info').read_text(),
          'base': str(base), 'artifacts': artifacts,
          'device_initialized': False, 'connections_attempted': False,
          'kernel_launched': False, 'data_tested': False}
(base/'compile-result.json').write_text(json.dumps(report))
print(json.dumps(report), flush=True)
