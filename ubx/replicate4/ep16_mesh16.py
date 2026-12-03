"""Build a pinned EP16 revision and run equal-volume 16-card MEM exchanges."""
import argparse
import json
from pathlib import Path, PurePosixPath
import re
import shlex
import sys

import benchmark
import ep16_performance

RUN = r"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

root, revision, clock, requested_path, attempt, selected_tokens, launch_gap = sys.argv[1:]
root = Path(root)
assert (root / 'build-revision').read_text().strip() == revision
out = root / f'mesh16-{requested_path}-{attempt}'
assert not out.exists(), 'prior mesh16 execution directory exists'
devices = tuple(range(16))
cases = (1, 4, 8, 16, 32, 64, 128, 256)
if selected_tokens:
    tokens = int(selected_tokens)
    assert tokens in cases
    cases = (tokens,)
groups_by_path = {
    'mesh_4x4p': [[base + lane for lane in range(4)] for base in (0, 4, 8, 12)],
    'mesh_2x8p': [[0, 4, 8, 12], [1, 5, 9, 13], [2, 6, 10, 14], [3, 7, 11, 15]],
}
selected = tuple(groups_by_path) if requested_path == 'both' else (requested_path,)

deadline = time.monotonic() + 120
with ThreadPoolExecutor(max_workers=len(devices)) as pool:
    while True:
        busy = [device for device, pids in zip(devices, pool.map(device_occupants, devices)) if pids]
        if not busy or time.monotonic() >= deadline:
            break
        time.sleep(5)
(root / f'{out.name}-occupancy.json').write_text(json.dumps({'busy': busy}))
if busy:
    raise RuntimeError(f'occupied NPUs after wait: {busy}')

launch_gap = float(launch_gap)
if launch_gap:
    import ctypes

    acl = ctypes.CDLL('libascendcl.so')
    acl.aclInit.argtypes = [ctypes.c_char_p]
    for operation in ('aclrtSetDevice', 'aclrtResetDevice'):
        getattr(acl, operation).argtypes = [ctypes.c_int32]
    code = acl.aclInit(None)
    if code:
        raise RuntimeError(f'ACL preflight init: {code}')
    probe = []
    try:
        for device in devices:
            opened = acl.aclrtSetDevice(device)
            released = acl.aclrtResetDevice(device) if opened == 0 else None
            probe.append(dict(device=device, set_device=opened, release_context=released))
            time.sleep(launch_gap)
    finally:
        acl.aclFinalize()
        (root / f'{out.name}-device-probe.json').write_text(json.dumps(probe))
    if any(row['set_device'] or row['release_context'] for row in probe):
        raise RuntimeError('ACL device preflight failed')

offsets = [slot * 40 + offset for slot in range(16) for offset in (0, 20, 30)]
offsets.extend(range(640, 642))
for port in range(17000, 48000, 800):
    try:
        for offset in offsets:
            with socket.socket() as probe:
                probe.bind(('127.0.0.1', port + offset))
    except OSError:
        continue
    break
else:
    raise RuntimeError('no free mesh16 port set')

runner = root / 'source/dispatch/dispatch-release/tests/hardware/run_ep16_first_hop.py'
if selected_tokens or launch_gap:
    entry = [
        'from pathlib import Path',
        'import subprocess, sys, time',
        f'sys.path.insert(0, {str(runner.parent)!r})',
        'import run_ep16_first_hop as runner',
    ]
    if selected_tokens:
        entry.append(f'runner.token_counts = lambda args: {cases!r}')
    if launch_gap:
        entry.extend([
            'class StaggeredWorker(subprocess.Popen):',
            '    def __init__(self, command, *args, **kwargs):',
            '        super().__init__(command, *args, **kwargs)',
            '        if Path(command[0]).name in {"ubx_clock_calibrate", "ubx_ep16_first_hop"}:',
            f'            time.sleep({launch_gap!r})',
            'subprocess.Popen = StaggeredWorker',
        ])
    entry.append('runner.main()')
    cmd = [sys.executable, '-c', '\n'.join(entry)]
else:
    cmd = [sys.executable, str(runner)]
cmd.extend(['--mesh16', '--build', str(root / 'dispatch-build'),
            '--output', str(out), '--port', str(port), '--clock-install', clock])
if requested_path != 'both':
    cmd.extend(['--path', requested_path])
with (root / f'{out.name}-controller.log').open('w') as log:
    checked = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=1500)
if checked.returncode:
    raise RuntimeError(f'mesh16 controller exited {checked.returncode}')

summary = json.loads((out / 'summary.json').read_text())
assert set(summary) == set(selected)
result = {}
for path in selected:
    assert set(map(int, summary[path])) == set(cases)
    groups = groups_by_path[path]
    targets = {rank: set(group) - {rank} for group in groups for rank in group}
    totals = {}
    for tokens in cases:
        row = summary[path][str(tokens)]
        assert tuple(row['devices']) == devices
        assert row['passed'] and row['clock_aligned'] and row['round_end_barrier'] and row['backend'] == 'mem'
        assert (row['warmup'], row['measured'], row['peer_groups']) == (10, 50, groups)
        assert row['directed_paths'] == 48
        assert row['bytes_per_rank'] == 3 * tokens * 4096
        assert row['total_bytes_per_round'] == 48 * tokens * 4096
        assert row['forwarders_per_rank'] == 3 * min(tokens, 12)
        trace = json.loads((out / path / f'tokens{tokens}/first-hop.last.trace.json').read_text())
        lanes = {}
        for event in trace['traceEvents']:
            if event['ph'] != 'X':
                continue
            assert event['name'] == 'MTE3 send' and event['dur'] > 0
            rank = event['pid']
            peer, = event['args']['target_devices']
            assert event['args']['round'] == 59 and peer in targets[rank]
            lanes[rank, peer] = lanes.get((rank, peer), 0) + event['args']['bytes']
        assert len(lanes) == row['directed_paths'] and set(lanes.values()) == {tokens * 4096}
        totals[tokens] = [round(row['slowest_rank'][key], 3) for key in ('mean_us', 'p95_us')]
        totals[tokens].extend([round(row['aggregate_effective_GBps'], 3),
                               round(row['start_skew_us']['p95_us'], 3)])
    result[path] = dict(groups=groups, directed_paths=48, cases=totals)
print(json.dumps(dict(revision=revision, warmup=10, measured=50, devices_idle_before_run=True, launch_gap_s=launch_gap,
    columns=['mean_us', 'p95_us', 'total_GBps', 'start_skew_p95_us'],
    experiments=result, result_dir=str(out)), separators=(',', ':')))
"""


def run(args):
    revision = args['revision']
    assert re.fullmatch(r'[a-f0-9]{40}', revision)
    path = args.get('path', 'both')
    assert path in ('both', 'mesh_4x4p', 'mesh_2x8p')
    attempt = int(args.get('attempt', 1))
    assert attempt > 0
    selected_tokens = str(args['tokens']) if 'tokens' in args else ''
    launch_gap = float(args.get('launch_gap_s', 0))
    assert 0 <= launch_gap <= 1
    host = ep16_performance.DEFAULT_HOST
    root = PurePosixPath(f'/root/ubx-ep16-mesh16-{revision[:7]}')
    clock = ep16_performance.CLOCK_ROOT
    ep16_performance.prepare(host, root, revision, clock, ('src/include',))
    helpers = Path(__file__).with_name('run_remote.py').read_text(encoding='utf-8')
    start = 'def device_occupants('
    occupancy = start + helpers.split(start, 1)[1].split('\n\ndef occupants(', 1)[0]
    payload = RUN.replace('deadline = time.monotonic()', occupancy + '\n\ndeadline = time.monotonic()', 1)
    runtime = ep16_performance.RUNTIME
    library = shlex.quote(f'{runtime}/lib:{runtime}/lib64:{root}/dispatch-build')
    python = shlex.join(['python3', '-', str(root), revision, str(clock / 'clock-install'),
                         path, str(attempt), selected_tokens, str(launch_gap)])
    shell = (f'source {shlex.quote(ep16_performance.TOOLKIT)} >/dev/null && '
             f'export LD_LIBRARY_PATH={library}:"${{LD_LIBRARY_PATH:-}}" && exec {python}')
    return json.loads(benchmark.ssh(host, shlex.join(['bash', '-lc', shell]), payload=payload.encode(),
                                    timeout=1700, stage='EP16 mesh16 test'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, required=True)
    try:
        print(json.dumps(run(json.loads(parser.parse_args().args_file.read_bytes())), separators=(',', ':')))
    except Exception as error:
        print(json.dumps(dict(error_type=type(error).__name__, detail=str(error)[:300])))
        sys.exit(1)
