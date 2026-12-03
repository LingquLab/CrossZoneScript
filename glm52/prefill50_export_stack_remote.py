"""Read bounded stack samples from verified task exporters and NPU occupancy."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
RUN = ROOT / 'prefill50-20261202-1/baseline-20261203-3'
WORK = RUN / 'parallel-export-1'
rank = int(sys.argv[1])
receipt = json.loads((RUN / 'launch-receipt.json').read_text())
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
state = json.loads((WORK / 'status.json').read_text())
groups = {row['pid'] for row in state['profiles'].values() if row['status'] == 'RUNNING'}


def snapshot():
    result = {}
    for path in Path('/proc').glob('[0-9]*/stat'):
        try:
            fields = path.read_text().rsplit(')', 1)[1].split()
            pid = int(path.parent.name)
            if path.stat().st_uid == os.getuid() and int(fields[3]) in groups and pid not in groups and fields[0] != 'Z':
                result[pid] = {'ticks': int(fields[11]) + int(fields[12]), 'start': fields[19], 'sid': int(fields[3])}
        except (OSError, ValueError):
            pass
    return result


def frame_lists(value):
    if isinstance(value, dict):
        if isinstance(value.get('frames'), list):
            yield value['frames']
        for key, child in value.items():
            if key != 'frames':
                yield from frame_lists(child)
    elif isinstance(value, list):
        for child in value:
            yield from frame_lists(child)


def stack(pid, proof, json_supported):
    now = snapshot().get(pid)
    assert now and now['start'] == proof['start'] and now['sid'] == proof['sid'], 'exporter identity changed'
    command = [shutil.which('py-spy'), 'dump', '--pid', str(pid)]
    if json_supported:
        command.append('--json')
    p = subprocess.run(command, capture_output=True, text=True, timeout=15)
    (WORK / ('stack-probe-1-' + str(pid) + '.stdout')).write_text(p.stdout)
    (WORK / ('stack-probe-1-' + str(pid) + '.stderr')).write_text(p.stderr)
    result = {'pid': pid, 'exit': p.returncode, 'cpu_ticks_delta_1s': proof['delta'], 'threads': [], 'error_markers': {name: name in p.stderr.lower() for name in ('permission denied', 'operation not permitted', 'failed to get', 'error')}}
    if p.returncode == 0 and json_supported:
        data = json.loads(p.stdout)
        for frames in frame_lists(data):
            if len(result['threads']) == 2:
                break
            selected = []
            for frame in frames[:8]:
                if not isinstance(frame, dict):
                    continue
                selected.append({'function': str(frame.get('name', frame.get('function', '')))[:120], 'file': Path(str(frame.get('filename', frame.get('file', '')))).name[:120], 'line': frame.get('line', frame.get('line_number'))})
            result['threads'].append(selected)
        result['json_top_level'] = type(data).__name__
        if isinstance(data, dict):
            result['json_field_names'] = list(data)[:12]
    elif p.returncode == 0:
        result['stack_locations'] = [line.strip()[:220] for line in p.stdout.splitlines() if re.search(r'\([^\n]+\.(?:py|pyc):\d+\)', line)][:8]
    return result


def device(device_id):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device_id)], capture_output=True, text=True, timeout=8)
    processes = [int(x) for x in re.findall(r'Process id\s*:\s*(\d+)', p.stdout)]
    recognized = bool(re.search(r'NPU ID\s*:\s*' + str(device_id) + r'(?:\s|$)', p.stdout))
    status = 'busy' if p.returncode == 0 and processes else 'idle' if p.returncode == 0 and recognized else 'unknown'
    authorized = all(rank == 1 and device_id == 0 and pid == 1520434 for pid in processes)
    return {'device': device_id, 'state': status, 'pids': processes[:12], 'shared_occupancy_authorized': bool(processes) and authorized, 'allowed_for_test': status != 'unknown' and authorized}


before = snapshot()
time.sleep(1)
after = snapshot()
hot = []
for pid, row in after.items():
    if pid in before and row['start'] == before[pid]['start']:
        row['delta'] = row['ticks'] - before[pid]['ticks']
        if row['delta'] > 0:
            hot.append((pid, row))
hot.sort(key=lambda pair: pair[1]['delta'], reverse=True)
result = {'read_only': True, 'kernel_launch': False, 'rank': rank, 'observed_unix': time.time(), 'export_status': state['status'], 'hot_parser_count': len(hot), 'stacks': []}
tool = shutil.which('py-spy')
if tool:
    help_result = subprocess.run([tool, 'dump', '--help'], capture_output=True, text=True, timeout=8)
    for pid, proof in hot[:2]:
        result['stacks'].append(stack(pid, proof, '--json' in help_result.stdout))
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    result['devices'] = list(pool.map(device, range(8)))
result['device_preflight_pass'] = all(row['allowed_for_test'] for row in result['devices'])
artifacts = {
    'hccltest': (ROOT / 'hccltest-build-1/src/bin/all_gather_test', 'e76c5ed9dfe459be781b7b257e1ac4457e44a4b20f8b9b31fcdffa7a501932ee'),
    'tilexr': (ROOT / 'tilexr-25ea3197-build-1/install-2/bin/tilexr_collective_perf', 'b7859439485905676fee1e3101964ab77f2347d8083aa4ae14add55b2d4263fd'),
}
result['binary_hashes_match'] = {name: hashlib.sha256(path.read_bytes()).hexdigest() == expected for name, (path, expected) in artifacts.items()}
output = json.dumps(result)
assert len(output.encode()) < 14000
(WORK / 'stack-probe-1.json').write_text(output)
print(output)
