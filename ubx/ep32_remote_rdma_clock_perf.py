"""Calibrate clocks in isolated processes, then verify a full-profile EP32 batch."""
import hashlib
import json
import pathlib
import socket
import subprocess
import sys
from types import SimpleNamespace

cfg = json.loads(pathlib.Path(sys.argv[1]).read_text())
root, build = pathlib.Path(cfg['root']), pathlib.Path(cfg['build'])
out = root / 'results' / cfg['label']
calibration = root / 'calibration' / cfg['label']
read_only = cfg.get('read_only',False)
assert type(read_only) is bool
if read_only:
    assert out.is_dir() and calibration.is_dir(), 'Saved performance data is absent'
else:
    assert not out.exists() and not calibration.exists(), 'Inspect prior effects; do not replay'


def check_idle():
    for device in range(16):
        p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                           capture_output=True, text=True, timeout=15)
        assert p.returncode == 0 and 'No process in device.' in p.stdout, (device, p.returncode)


if not read_only:
    check_idle()
    for port in range(cfg['port'], cfg['port'] + 520):
        with socket.socket() as probe:
            probe.bind(('0.0.0.0', port))
artifacts = {}
for name in ['ubx_dispatch_hardware_ep32', 'ubx_dispatch_ep32.o',
             'ubx_dispatch_round_barrier.o', 'libubx_dispatch_host.so', 'libdeepep_ep32_transport.so']:
    path = build / name
    assert path.is_file()
    artifacts[name] = hashlib.sha256(path.read_bytes()).hexdigest()
cache = (root/'build/CMakeCache.txt').read_text()
assert 'UBX_USE_DEEPEP_RDMA:BOOL=ON' in cache and 'UBX_RDMA_CAPTURE_VIEW:BOOL=OFF' in cache
assert artifacts['ubx_dispatch_ep32.o'] == cfg['kernel_sha256'], 'Unqualified dispatch kernel'
p = subprocess.run(['ldd', str(build / 'ubx_dispatch_hardware_ep32')],
                   capture_output=True, text=True, timeout=15)
assert p.returncode == 0 and 'not found' not in p.stdout
assert ('libtile-comm.so' in p.stdout) == (cfg['variant'] == 'original')
runner = pathlib.Path(cfg['runner'])
sys.path.insert(0, str(runner.parent))
from clock_calibration import calibrate
from clock_results import corrected_entry

clock_root = pathlib.Path('/root/ep32-clock-3c7195b5fc8b')
assert (clock_root/'runtime/.ubx-clock-revision').read_text().strip() == '3c7195b5fc8bc1584fcb05f891bc32d07e359dff'
if not read_only:
    calibration.mkdir(parents=True)
    args = SimpleNamespace(output=calibration, build=clock_root / 'tools',
                           clock_install=clock_root / 'install', devices=list(range(16)),
                           local_ranks=16, host_index=cfg['index'],
                           coordinator=cfg['coordinator'], port=cfg['port'])
    calibrate(args, cfg['nics'])
    command = ['python3', str(runner), '--host-index', str(cfg['index']), '--local-ranks', '16',
               '--devices', *map(str, range(16)), '--nics', *cfg['nics'],
               '--coordinator', cfg['coordinator'], '--port', str(cfg['port']),
               '--build', str(build), '--output', str(out), '--bs', str(cfg['bs']),
               '--tick-hz', '1000000000', '--revision', cfg['revision'],
               '--profile-mode', 'full', '--measured', '30', '--no-stats',
               '--clock-models', str(args.clock_models), '--clock-kernel', str(args.clock_kernel)]
    with (root / (cfg['label'] + '-controller.log')).open('wb') as log:
        p = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=300)
    assert p.returncode == 0, 'Inspect controller and rank logs'
result = json.loads((out / 'host-result.json').read_text())
assert result['passed'] and result['clock_aligned'] and result['profile_mode'] == 'full'
assert not result['statistics_enabled'] and result['measured'] == 30 and len(result['ranks']) == 16
assert result['revision'] == cfg['revision']
assert all(row['verified'] and row['verified_rounds'] == 40 for row in result['ranks'])
rounds = {}
traces = []
models = []
route_hashes = set()
for rankdir in sorted(out.glob('rank*'), key=lambda path: int(path.name[4:])):
    rows = [json.loads(line) for line in (rankdir / 'rounds.jsonl').read_text().splitlines()]
    model = json.loads((rankdir / 'clock-models.json').read_text())
    assert len(rows) == 40 and model['schema'] == 'ubx-clock-alignment-v2'
    assert model['period_cycles'] == 1000000 and len(model['targets']) == 40
    for kind in ('local', 'bridge'):
        entry = model[kind]
        assert entry['state'] == 2 and entry['frequency'] == 1000000000
        assert entry['window_us'] == 20000000 and entry['span'] >= 20000000000
        assert entry['samples'] >= 4 and abs(entry['rate']) < .001
    models.append({'rank': model['rank'], 'local_samples': model['local']['samples'],
                   'bridge_samples': model['bridge']['samples'],
                   'local_rate': model['local']['rate'], 'bridge_rate': model['bridge']['rate']})
    for row in rows:
        assert row['verified'] and row['clock_aligned'] and row['kernel_profile_enabled']
        assert row['profile_mode'] == 'full' and row['revision'] == cfg['revision']
        assert len(row['cores']) == 56 and row['clock_target'] == model['targets'][row['round']]
        route_hashes.add(row['route_sha256'])
        starts = [corrected_entry(model, core['profile']['start']) for core in row['cores']]
        ends = [corrected_entry(model, core['profile']['end']) for core in row['cores']]
        durations = [(core['profile']['end'] - core['profile']['start']) / 1000 for core in row['cores']]
        assert min(durations) > 0
        entry_lag = float((min(starts) - row['clock_target']) / 1000)
        assert 0 <= entry_lag < 250, 'Corrected entry misses shared target'
        rounds.setdefault(row['round'], []).append({
            'rank': row['rank'], 'target': row['clock_target'], 'start': str(min(starts)),
            'end': str(max(ends)), 'core_max_us': max(durations),
            'event_us': row['dispatch_kernel_us'], 'entry_lag_us': entry_lag})
    trace = rankdir / 'dispatch.last.trace.json'
    data = json.loads(trace.read_text())
    assert data['metadata']['clock_aligned'] and data['metadata']['revision'] == cfg['revision']
    assert data['metadata']['round'] == 39
    traces.append({'rank': model['rank'], 'sha256': hashlib.sha256(trace.read_bytes()).hexdigest()})
assert len(route_hashes) == 1 and len(traces) == 16
summary = {'variant': cfg['variant'], 'host_index': cfg['index'], 'bs': cfg['bs'],
           'revision': cfg['revision'], 'output': str(out), 'passed': True,
           'profile_mode': 'full', 'clock_aligned': True, 'warmup': 10, 'measured': 30, 'capture_view': False, 'device_rdma_api': 'deep_ep::rdma',
           'route_sha256': next(iter(route_hashes)), 'artifacts': artifacts, 'traces': traces,
           'models': models, 'rounds': rounds}
if not (out / 'clock-performance.json').exists():
    (out / 'clock-performance.json').write_text(json.dumps(summary))
print(json.dumps(summary))
