"""在空闲窗口通过 UniTest 校验候选，并使用同一 Worker 做 device-time 配对比较。"""
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import statistics
import subprocess
import sys
import time
import uuid

root = Path(sys.argv[1]).resolve()
phase = sys.argv[2]
assert phase in ('smoke', 'correctness', 'perf', 'perf_single', 'report', 'audit')
manifest = json.loads((root / 'manifest.json').read_text())
assert manifest['revision'] == sys.argv[3] and manifest['shared_host_and_worker']
for item in manifest['files'].values():
    assert hashlib.sha256(Path(item['kernel']).read_bytes()).hexdigest() == item['kernel_sha256']
out = root / 'results'
out.mkdir(exist_ok=True)
state_file = out / 'state.json'
state = json.loads(state_file.read_text()) if state_file.exists() else {}
lock = (root / 'run.lock').open('a')
if phase != 'report':
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
deadline = time.monotonic() + 950
sizes = (512, 2048, 32768, 33280, 33792, 65536, 1048576)
perf_batches = 1 if phase == 'perf_single' else 3

def save():
    temporary = state_file.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, indent=2) + '\n')
    temporary.replace(state_file)

def occupancy():
    result = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=12)
    present = {int(x) for x in re.findall(r'^\|\s*(\d+)\s*\|\s*Ascend950', result.stdout, re.M)}
    assert result.returncode == 0 and present == set(range(8)), 'Unknown device visibility'
    idle = {int(x) for x in re.findall(r'No running processes found in NPU (\d+)\b', result.stdout)}
    owners = {int(pid) for _, pid in re.findall(r'^\|\s*(\d+)\s*\|\s*(\d+)\s*\|', result.stdout, re.M)}
    (out / 'occupancy-latest.log').write_text(result.stdout + result.stderr)
    return idle, owners


def task_processes():
    active = []
    for process in Path('/proc').iterdir():
        if not process.name.isdigit() or int(process.name) == os.getpid():
            continue
        try:
            argv = (process / 'cmdline').read_bytes().decode(errors='replace').split('\0')
            if any(a.startswith((str(root / 'candidate-install') + '/', str(root / 'baseline-install') + '/')) or a == str(root / 'optimize_runner.py') for a in argv):
                active.append(int(process.name))
        except OSError:
            pass
    return active


def descendants(pid):
    links = [tuple(map(int, line.split())) for line in
             subprocess.check_output(['ps', '-eo', 'pid=,ppid='], text=True, timeout=5).splitlines()]
    owned = {pid}
    while True:
        expanded = owned | {child for child, parent in links if parent in owned}
        if expanded == owned:
            return owned
        owned = expanded


def identity(pid):
    try:
        return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def stop_own(process, owned):
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        remaining = [pid for pid, token in owned.items() if token and identity(pid) == token]
        for pid in remaining:
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
        if remaining:
            time.sleep(1)
    assert not task_processes(), 'Task cleanup is incomplete'


def distribution(values):
    values = list(values)
    return {'min': min(values), 'median': statistics.median(values), 'max': max(values)} if values else None


def command_for(folder, engine, size, mode, rounds):
    install = Path(manifest['files'][engine]['install'])
    template = install / 'share/tilexr-unitest/cases/alltoall_mem_sentinel.json'
    case = json.loads(template.read_text())
    case.update(id=f'alltoall-mem-sentinel-int32-{size // 4}', elements_per_peer=size // 4)
    case_path = folder / 'case.json'
    case_path.write_text(json.dumps(case, indent=2) + '\n')
    command = [str(install / 'bin/tilexr-unitest'), '--case', str(case_path),
               '--devices', '0,1,2,3,4,5,6,7', '--target', 'npu', '--mode', mode,
               '--iterations', str(rounds), '--no-profiling', '--init-timeout', '60',
               '--timeout', '60', '--exit-timeout', '60', '--output-dir', str(folder / 'unitest')]
    if mode == 'correctness':
        command += ['--check-schedule', 'every_iteration']
    else:
        command += ['--timing', 'acl_event_device', '--warmup', '30', '--batches', str(perf_batches)]
    env = dict(os.environ)
    for key in list(env):
        if key.startswith('TILEXR_PROFILING_') or key == 'TILEXR_KERNEL_VARIANT':
            env.pop(key)
    lib = next(install.rglob('libtilexr-collectives.so')).parent
    env.update(ASCEND_RT_VISIBLE_DEVICES='0,1,2,3,4,5,6,7', ASCEND_GLOBAL_LOG_LEVEL='2',
               ASCEND_PROCESS_LOG_PATH=str(folder / 'plog'))
    env['LD_LIBRARY_PATH'] = ':'.join([str(lib), '/usr/local/Ascend/driver/lib64/driver',
        '/usr/local/Ascend/driver/lib64/common', '/usr/local/Ascend/driver/lib64', env.get('LD_LIBRARY_PATH', '')])
    return command, env


def parse(folder, engine, size, mode, rounds, batches=3):
    report = json.loads((folder / 'unitest/result.json').read_text())
    assert report['status'] == 'passed' and report['case']['backend'] == 'memory_sentinel'
    assert report['case']['elements_per_peer'] * 4 == size and report['case']['dtype'] == 'int32'
    assert all(report['phases']['release'][str(rank)]['status'] == 'passed' for rank in range(8))
    install = Path(manifest['files'][engine]['install']).resolve()
    for rank in map(str, range(8)):
        library = Path(report['phases']['init'][rank]['data']['loaded_libraries']['TileXRAllToAllMemSentinel'])
        assert library.resolve().is_relative_to(install)
    if mode == 'correctness':
        assert report['last_passed_checkpoint'] == rounds and len(report['checkpoints']) == rounds
        for rank in map(str, range(8)):
            seeds = [row['validate'][rank]['data']['checks'][0]['seed'] for row in report['checkpoints']]
            assert len(set(seeds)) == rounds
        return {'rounds': rounds, 'ranks': 8}
    measurement = report['measurement']
    assert measurement['method'] == 'acl_event_device'
    assert (measurement['warmup'], measurement['iterations'], measurement['batches']) == (30, 100, batches)
    assert len(report['event_batches']) == batches
    assert all(batch['validate'][str(rank)]['status'] == 'passed'
               for batch in report['event_batches'] for rank in range(8))
    ranks = {rank: value['batch_average_summary']['mean_us'] for rank, value in measurement['per_rank'].items()}
    assert set(ranks) == set(map(str, range(8))) and all(math.isfinite(v) and v > 0 for v in ranks.values())
    return {'rank0_us': ranks['0'], 'per_rank_us': ranks,
            'rank0_batches_us': [batch['acl_event_device_average_us'] for batch in measurement['per_rank']['0']['batches']],
            'warmup': 30, 'iterations': 100, 'batches': batches, 'timing': 'acl_event_device'}


def run_point(label, engine, size, mode, rounds):
    if label in state:
        assert state[label]['status'] == 'passed', 'Inspect previous failure before resuming'
        return True
    assert not task_processes()
    consecutive = 0
    while time.monotonic() < deadline - 180:
        idle, _ = occupancy()
        consecutive = consecutive + 1 if idle == set(range(8)) else 0
        if consecutive == 2:
            break
        time.sleep(5)
    if consecutive != 2:
        return False
    folder = out / label
    assert not folder.exists(), 'Inspect unfinished output before resuming'
    folder.mkdir()
    command, env = command_for(folder, engine, size, mode, rounds)
    (folder / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
    started = time.monotonic()
    reason = ''
    with (folder / 'controller.log').open('wb') as log:
        process = subprocess.Popen(command, cwd=folder, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        owned = {}
        try:
            while process.poll() is None:
                for pid in descendants(process.pid):
                    owned.setdefault(pid, identity(pid))
                _, owners = occupancy()
                for pid in descendants(process.pid):
                    owned.setdefault(pid, identity(pid))
                if any(Path(f'/proc/{pid}').exists() for pid in owners - owned.keys()):
                    reason = 'foreign_process_detected'
                    break
                if time.monotonic() - started > 180:
                    reason = 'test_timeout'
                    break
                time.sleep(1)
        finally:
            stop_own(process, owned)
    if reason or process.returncode:
        state[label] = {'status': 'interrupted' if reason == 'foreign_process_detected' else 'failed',
                        'reason': reason or 'nonzero_exit', 'exit': process.returncode}
        save()
        if reason == 'foreign_process_detected':
            archive = out / 'interrupted' / (label + '-' + uuid.uuid4().hex[:8])
            archive.mkdir(parents=True)
            (archive / 'point.json').write_text(json.dumps(state[label]) + '\n')
            folder.rename(archive / 'output')
            del state[label]
            save()
            return None
        raise RuntimeError(label + ': ' + state[label]['reason'])
    result = parse(folder, engine, size, mode, rounds, perf_batches)
    state[label] = dict(result, status='passed', engine=engine, peer_bytes=size, mode=mode)
    save()
    return True


def summary(status):
    table = []
    single = phase == 'perf_single' or any(label.startswith('perf-single-') for label in state)
    prefix, repeats = ('perf-single', 5) if single else ('perf', 3)
    for size in (2048, 32768, 33280):
        row = {'peer_bytes': size}
        for engine in ('baseline', 'candidate'):
            values = [state[f'{prefix}-r{repeat}-p{size}-{engine}']['rank0_us'] for repeat in range(repeats)
                      if f'{prefix}-r{repeat}-p{size}-{engine}' in state]
            row[engine] = {'runs': len(values), 'samples_us': values,
                           'median_us': statistics.median(values) if values else None}
        if row['baseline']['runs'] == row['candidate']['runs'] == repeats:
            ratios = [c / b for c, b in zip(row['candidate']['samples_us'], row['baseline']['samples_us'])]
            row['paired_latency_ratio'] = distribution(ratios)
        table.append(row)
    return {'status': status, 'phase': phase, 'root': str(root), 'revision': manifest['revision'],
            'kernel_hashes': {name: item['kernel_sha256'] for name, item in manifest['files'].items()},
            'completed_points': len(state), 'results': state, 'table': table, 'table_profile': prefix,
            'active_task_pids': task_processes(), 'npu_tests_started': phase not in ('report', 'audit')}


try:
    if phase == 'audit':
        assert not task_processes()
        expected = {'correctness-30-p33280'} | {f'correctness-300-p{size}' for size in sizes}
        expected |= {f'perf-single-r{repeat}-p{size}-{engine}' for repeat in range(5)
                     for size in (2048, 32768, 33280) for engine in ('baseline', 'candidate')}
        if any(label.startswith('perf-r') for label in state):
            expected |= {f'perf-r{repeat}-p{size}-{engine}' for repeat in range(3)
                         for size in (2048, 32768, 33280) for engine in ('baseline', 'candidate')}
        assert set(state) == expected
        for name in ('tilexr_unitest_worker', 'libtile-comm.so', 'libtilexr-collectives.so'):
            paths = [next(Path(manifest['files'][engine]['install']).rglob(name)) for engine in ('baseline', 'candidate')]
            assert hashlib.sha256(paths[0].read_bytes()).digest() == hashlib.sha256(paths[1].read_bytes()).digest()
        for label, saved in state.items():
            assert saved['status'] == 'passed'
            rounds = saved.get('rounds', saved.get('iterations'))
            folder = out / label
            command = json.loads((folder / 'command.json').read_text())
            install = Path(manifest['files'][saved['engine']]['install'])
            assert command[0] == str(install / 'bin/tilexr-unitest') and '--no-profiling' in command
            assert command[command.index('--mode') + 1] == saved['mode']
            assert command[command.index('--iterations') + 1] == str(rounds)
            if saved['mode'] == 'perf':
                assert command[command.index('--timing') + 1] == 'acl_event_device'
                assert command[command.index('--warmup') + 1] == '30'
                assert command[command.index('--batches') + 1] == str(saved['batches'])
            else:
                assert command[command.index('--check-schedule') + 1] == 'every_iteration'
            parsed = parse(folder, saved['engine'], saved['peer_bytes'], saved['mode'], rounds, saved.get('batches', 3))
            assert all(parsed[key] == saved[key] for key in parsed)
        result = summary('audited')
        result.update(reports_reparsed=len(state), shared_host_and_worker_verified=True)
        print(json.dumps(result))
        sys.exit(0)
    points = []
    if phase in ('smoke', 'correctness'):
        rounds = 30 if phase == 'smoke' else 300
        for size in ((33280,) if phase == 'smoke' else sizes):
            points.append((f'correctness-{rounds}-p{size}', 'candidate', size, 'correctness', rounds))
    elif phase in ('perf', 'perf_single'):
        assert all(state.get(f'correctness-300-p{size}', {}).get('status') == 'passed' for size in sizes)
        repeats = 5 if phase == 'perf_single' else 3
        prefix = 'perf-single' if phase == 'perf_single' else 'perf'
        for repeat in range(repeats):
            for size in (2048, 32768, 33280):
                order = ('baseline', 'candidate') if repeat % 2 == 0 else ('candidate', 'baseline')
                for engine in order:
                    points.append((f'{prefix}-r{repeat}-p{size}-{engine}', engine, size, 'perf', 100))
    waiting = False
    interruptions = 0
    for point in points:
        while True:
            done = run_point(*point)
            if done is not None:
                break
            interruptions += 1
            if interruptions >= 10:
                done = False
                break
        if not done:
            waiting = True
            break
    print(json.dumps(summary('waiting_for_idle' if waiting else 'complete')))
except Exception as error:
    print(json.dumps({'status': 'failed', 'phase': phase, 'error': str(error)[:500],
                      'root': str(root), 'completed_points': len(state)}), file=sys.stderr)
    raise SystemExit(1) from None
