"""Run one bounded EP32 case with its existing independent correctness oracle."""
import hashlib
import json
import pathlib
import socket
import subprocess
import sys

cfg = json.loads(pathlib.Path(sys.argv[1]).read_text())
root = pathlib.Path(cfg['root'])
build_directory = cfg.get('build_directory', 'build')
assert build_directory in ('build', 'build-production')
build = root / build_directory / 'experiments/ubx_dispatch'
out = root / 'results' / cfg['label']
assert not out.exists(), 'Result directory already exists; inspect prior effects instead of replaying'


def idle(device):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                       text=True, capture_output=True, timeout=12)
    return {'device': device, 'idle': p.returncode == 0 and 'No process in device.' in p.stdout,
            'exit': p.returncode, 'diagnostic': (p.stdout + p.stderr)[:850]}


def assert_idle():
    # Query serially: concurrent npu-smi calls did not yield reliable results here.
    states = [idle(device) for device in range(16)]
    assert all(s['idle'] for s in states), json.dumps([s for s in states if not s['idle']])


cache=(root/build_directory/'CMakeCache.txt').read_text()
expected_capture = cfg.get('capture_view', True)
assert type(expected_capture) is bool
assert ('UBX_RDMA_CAPTURE_VIEW:BOOL=' + ('ON' if expected_capture else 'OFF')) in cache
assert 'UBX_USE_DEEPEP_RDMA:BOOL=ON' in cache, 'Wrong device RDMA backend'
commands=(build/'CMakeFiles/ubx_dispatch_kernel.dir/build.make').read_text()
assert ('-DUBX_RDMA_CAPTURE_VIEW=1' in commands) == expected_capture
assert '-DUBX_DEEPEP_RDMA=1' in commands, 'DeepEP RDMA kernel was not selected'
assert '-cce-aicore-addr-transform' in commands, 'Original compiler configuration was not restored'
assert_idle()
# Reserve no ports persistently; fail before launching if this range is occupied.
for port in range(cfg['port'], cfg['port'] + 520):
    with socket.socket() as probe:
        try:
            probe.bind(('0.0.0.0', port))
        except OSError as error:
            raise RuntimeError('Preflight port ' + str(port) + ': ' + str(error)) from error
artifacts = {}
for name in ['libdeepep_ep32_transport.so', 'libubx_dispatch_host.so',
             'ubx_dispatch_hardware_ep32', 'ubx_dispatch_ep32.o', 'ubx_dispatch_round_barrier.o']:
    p = build / name
    assert p.is_file() and p.stat().st_size > 0
    artifacts[name] = hashlib.sha256(p.read_bytes()).hexdigest()
p = subprocess.run(['ldd', str(build / 'ubx_dispatch_hardware_ep32')], text=True,
                   capture_output=True, timeout=15)
assert p.returncode == 0 and 'not found' not in p.stdout and 'libtile-comm' not in p.stdout
worker = root / 'source/experiments/ubx_dispatch/tests/hardware/run_dispatch_node.py'
command = ['python3', str(worker), '--host-index', str(cfg['index']), '--local-ranks', '16',
    '--devices', *map(str, range(16)), '--nics', *cfg['nics'], '--coordinator', cfg['coordinator'],
    '--port', str(cfg['port']), '--build', str(build), '--output', str(out), '--bs', str(cfg['bs']),
    '--tick-hz', '1000000000', '--revision', cfg['revision'], '--profile-mode', cfg['profile'],
    '--measured', str(cfg['measured'])]
with (root / (cfg['label'] + '-controller.log')).open('wb') as log:
    p = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=300)
assert p.returncode == 0, 'Controller failed; inspect this task root controller/worker logs'
result = json.loads((out / 'host-result.json').read_text())
assert result['passed'] and result['revision'] == cfg['revision'] and len(result['ranks']) == 16
assert all(r['verified'] and r['verified_rounds'] == 10 + cfg['measured'] for r in result['ranks'])
assert_idle()
print(json.dumps({'host_index': cfg['index'], 'revision': cfg['revision'], 'bs': cfg['bs'],
    'profile': cfg['profile'], 'measured': cfg['measured'], 'passed': True, 'verified_ranks': 16,
    'verified_rank_rounds': 16 * (10 + cfg['measured']), 'output': str(out),
    'artifacts': artifacts, 'external_tilexr_library': False, 'device_rdma_api': 'deep_ep::rdma', 'host_resources': 'native_verbs', 'capture_view': expected_capture}))
