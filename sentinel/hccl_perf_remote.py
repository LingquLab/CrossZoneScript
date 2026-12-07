"""在八卡空闲窗口比较 Sentinel 与官方 HCCL 默认及 AIV，保留每项独立运行。"""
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
device_only = len(sys.argv) > 3 and sys.argv[3] == 'device'
iterations = 100 if device_only else 300
timing = 'acl_event_device' if device_only else 'acl_event'
assert phase in ('smoke', 'matrix', 'report', 'recover', 'repair_smoke', 'recover_matrix', 'repair_device')
manifest = json.loads((root / 'manifest.json').read_text())
assert manifest['candidate_revision'] == 'df06465be776010e54add4ae13274900dbb2c3b4'
work = root / 'hccl-compare'
preparation = json.loads((work / 'preparation.json').read_text())
binary = Path(preparation['binary'])
assert hashlib.sha256(binary.read_bytes()).hexdigest() == preparation['binary_sha256']
for artifact in manifest['files'].values():
    assert hashlib.sha256(Path(artifact['kernel']).read_bytes()).hexdigest() == artifact['kernel_sha256']
install = root / ('device-install' if device_only else 'candidate-install')
if device_only:
    device_manifest = json.loads((work / 'device-manifest.json').read_text())
    install = Path(device_manifest['install'])
    assert device_manifest['kernel_sha256'] == manifest['files']['candidate']['kernel_sha256']
    for name, artifact in device_manifest['artifacts'].items():
        assert hashlib.sha256(Path(artifact['path']).read_bytes()).hexdigest() == artifact['sha256']
out = work / ('results-device' if device_only else 'results')
out.mkdir(exist_ok=True)
state_file = out / 'state.json'
state = json.loads(state_file.read_text()) if state_file.exists() else {}
lock = (work / 'run.lock').open('a')
if phase != 'report':
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
deadline = time.monotonic() + 950
polls = 0


def save():
    temporary = state_file.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, indent=2) + '\n')
    temporary.replace(state_file)


def occupancy():
    global polls
    polls += 1
    result = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=12)
    present = {int(x) for x in re.findall(r'^\|\s*(\d+)\s*\|\s*Ascend950', result.stdout, re.M)}
    assert result.returncode == 0 and present == set(range(8)), 'Device visibility is unknown'
    idle = {int(x) for x in re.findall(r'No running processes found in NPU (\d+)\b', result.stdout)}
    owners = {int(pid) for _, pid in re.findall(r'^\|\s*(\d+)\s*\|\s*(\d+)\s*\|', result.stdout, re.M)}
    (out / 'occupancy-latest.log').write_text(result.stdout + result.stderr)
    return idle, owners


def task_processes():
    active = []
    prefixes = (str(install) + '/', str(root / 'baseline-install') + '/', str(binary),
                str(root / 'candidate-install') + '/', str(root / 'device-install'),
                str(work / 'perf_runner.py'), str(work / 'perf_device_runner.py'))
    for process in Path('/proc').iterdir():
        if not process.name.isdigit() or int(process.name) == os.getpid():
            continue
        try:
            argv = (process / 'cmdline').read_bytes().decode(errors='replace').split('\0')
            if any(argument.startswith(prefixes) for argument in argv):
                active.append(int(process.name))
        except OSError:
            pass
    return active


def descendants(pid):
    links = [tuple(map(int, row.split())) for row in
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


def archive_interruption():
    assert not task_processes(), 'Task processes still exist'
    points = [(label, p) for label, p in state.items() if p['status'] == 'interrupted']
    assert len(points) == 1 and points[0][1]['reason'] == 'foreign_process_detected'
    label, point = points[0]
    archive = out / 'interrupted' / (label + '-' + uuid.uuid4().hex[:8])
    archive.mkdir(parents=True)
    (archive / 'point.json').write_text(json.dumps(point, indent=2) + '\n')
    (archive / 'state-before.json').write_text(json.dumps(state, indent=2) + '\n')
    (out / label).rename(archive / 'output')
    del state[label]
    save()
    return archive


def stop_own(process, owned):
    # 先通知本次控制器释放自己的 rank，再按保存的进程身份收尾。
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
    assert not task_processes(), 'Task-owned process cleanup is incomplete'


def environment(folder):
    env = dict(os.environ)
    for name in list(env):
        if name.startswith('HCCL_') or name in ('TILEXR_KERNEL_VARIANT', 'TILEXR_PROFILING_OUTPUT_DIR'):
            env.pop(name)
    lib = next(install.rglob('libtilexr-collectives.so')).parent
    env.update(ASCEND_RT_VISIBLE_DEVICES='0,1,2,3,4,5,6,7', ASCEND_GLOBAL_LOG_LEVEL='2',
               ASCEND_PROCESS_LOG_PATH=str(folder / 'plog'), HCCL_CONNECT_TIMEOUT='120', HCCL_EXEC_TIMEOUT='120')
    env['LD_LIBRARY_PATH'] = ':'.join([str(lib), '/usr/local/openmpi/lib',
        '/usr/local/Ascend/driver/lib64/driver', '/usr/local/Ascend/driver/lib64/common',
        '/usr/local/Ascend/driver/lib64', env.get('LD_LIBRARY_PATH', '')])
    return env


def command_for(engine, peer_bytes, folder):
    if engine == 'sentinel':
        case = {2048: 'alltoall_mem_sentinel', 32768: 'alltoall_mem_sentinel_32k',
                33280: 'alltoall_mem_sentinel_32k_tail'}[peer_bytes]
        return [str(install / 'bin/tilexr-unitest'), '--case',
            str(install / 'share/tilexr-unitest/cases' / (case + '.json')),
            '--devices', '0,1,2,3,4,5,6,7', '--target', 'npu', '--mode', 'perf',
            '--timing', timing, '--warmup', '30', '--iterations', str(iterations), '--batches', '1',
            '--no-profiling', '--init-timeout', '60', '--timeout', '60', '--exit-timeout', '60',
            '--output-dir', str(folder / 'unitest')]
    assert engine in ('default', 'aiv_only')
    command = ['/usr/local/openmpi/bin/mpirun', '--oversubscribe', '--bind-to', 'none', '-np', '8',
               str(binary), '-p', '8', '-b', str(peer_bytes * 8), '-e', str(peer_bytes * 8),
               '-d', 'int32', '-t', '1' if device_only else '0', '-w', '30', '-n', str(iterations), '-c', '1']
    if engine == 'aiv_only':
        command += ['-a', 'aiv_only']
    return command


def parse_result(engine, peer_bytes, folder):
    if engine == 'sentinel':
        report = json.loads((folder / 'unitest/result.json').read_text())
        measurement = report['measurement']
        assert report['status'] == 'passed' and measurement['method'] == timing
        assert (measurement['warmup'], measurement['iterations'], measurement['batches']) == (30, iterations, 1)
        assert set(measurement['per_rank']) == set(map(str, range(8)))
        assert len(report['event_batches']) == 1
        validations = report['event_batches'][0]['validate']
        assert set(validations) == set(map(str, range(8)))
        assert all(value['status'] == 'passed' for value in validations.values())
        ranks = {rank: value['batch_average_summary']['mean_us']
                 for rank, value in measurement['per_rank'].items()}
        return {'rank0_us': ranks['0'], 'per_rank_us': ranks}
    text = (folder / 'controller.log').read_text(errors='replace')
    assert re.search(r'iters is ' + str(iterations) + r', warmup_iters is 30', text)
    assert not re.search(r'hccl interface return err|hccl_op_base execute failed|check[^\n]*failed|error while loading', text, re.I)
    rows = re.findall(r'^\s*(\d+)\s*\|\s*([0-9.eE+-]+)\s*\|[^\n]*\|\s*(\w+)\s*$', text, re.M)
    assert len(rows) == 1 and int(rows[0][0]) == peer_bytes * 8 and rows[0][2] == 'success', 'Official HCCL result is not successful'
    return {'rank0_us': float(rows[0][1]), 'official_check': rows[0][2]}


def run_point(repeat, peer_bytes, engine):
    label = f'r{repeat}-p{peer_bytes}-{engine}'
    if label in state:
        assert state[label]['status'] == 'passed', 'Inspect and recover the interrupted point first'
        return True
    assert not task_processes(), 'Existing task processes prevent a new launch'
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
    command = command_for(engine, peer_bytes, folder)
    (folder / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
    reason = ''
    started = time.monotonic()
    with (folder / 'controller.log').open('wb') as log:
        process = subprocess.Popen(command, cwd=folder, env=environment(folder), stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        owned = {}
        try:
            while process.poll() is None:
                for pid in descendants(process.pid):
                    owned.setdefault(pid, identity(pid))
                _, owners = occupancy()
                for pid in descendants(process.pid):
                    owned.setdefault(pid, identity(pid))
                foreign = {pid for pid in owners - owned.keys() if Path(f'/proc/{pid}').exists()}
                if foreign:
                    (folder / 'foreign-processes.json').write_text(json.dumps({
                        'detected_pids': sorted(foreign), 'own_pids': sorted(owned),
                        'npu_process_pids': sorted(owners)}, indent=2) + '\n')
                    reason = 'foreign_process_detected'
                    break
                if time.monotonic() - started > 180:
                    reason = 'test_timeout'
                    break
                time.sleep(1)
        finally:
            stop_own(process, owned)
    if reason or process.returncode != 0:
        state[label] = {'status': 'interrupted' if reason == 'foreign_process_detected' else 'failed',
                        'reason': reason or 'nonzero_exit', 'exit': process.returncode,
                        'engine': engine, 'peer_bytes': peer_bytes, 'repeat': repeat}
        save()
        raise RuntimeError(label + ': ' + state[label]['reason'])
    try:
        result = parse_result(engine, peer_bytes, folder)
        assert math.isfinite(result['rank0_us']) and result['rank0_us'] > 0
    except Exception:
        state[label] = {'status': 'failed', 'reason': 'result_validation_failed', 'exit': 0,
                        'engine': engine, 'peer_bytes': peer_bytes, 'repeat': repeat}
        save()
        raise
    state[label] = dict(result, status='passed', exit=0, engine=engine, peer_bytes=peer_bytes,
                        repeat=repeat, warmup=30, iterations=iterations, batches=1)
    save()
    return True


def summary(status):
    table = []
    for size in (2048, 32768, 33280):
        row = {'peer_bytes': size, 'rank_total_bytes': size * 8}
        for engine in ('sentinel', 'default', 'aiv_only'):
            values = [state[f'r{i}-p{size}-{engine}']['rank0_us'] for i in range(3)
                      if state.get(f'r{i}-p{size}-{engine}', {}).get('status') == 'passed']
            row[engine] = {'independent_runs': len(values), 'samples_us': values,
                           'median_us': statistics.median(values) if values else None}
        table.append(row)
    idle, _ = occupancy()
    timing_evidence = []
    timing_tokens = {}
    source_hash = hashlib.sha256()
    for source in sorted((work / 'official-source').rglob('*')):
        if source.is_file() and (source.suffix in ('.cc', '.h', '.cpp') or source.name == 'Makefile'):
            content = source.read_bytes()
            source_hash.update(str(source.relative_to(work / 'official-source')).encode() + b'\0' + content)
            text = content.decode(errors='replace')
            for token in ('aclrtEventElapsedTime', 'aclrtEventGetTimestamp', 'aclrtRecordEvent'):
                if token in text:
                    timing_tokens.setdefault(token, []).append(str(source.relative_to(work / 'official-source')))
            for index, line in enumerate(text.splitlines(), 1):
                if len(timing_evidence) < 8 and re.search(r'ElapsedTime|EventGetTimestamp|RecordEvent|onlydevicetime', line):
                    timing_evidence.append(source.name + ':' + str(index) + ': ' + line.strip())
    return {'status': status, 'candidate': manifest['candidate_revision'],
            'timing_profile': 'device' if device_only else 'submission',
            'unitest_timing': timing, 'hccl_t': 1 if device_only else 0, 'iterations': iterations,
            'unitest_revision': device_manifest['revision'] if device_only else manifest['host_build_revision'],
            'hccl_binary_sha256': preparation['binary_sha256'], 'root': str(work),
            'hccl_source_sha256': source_hash.hexdigest(), 'official_timing_tokens': timing_tokens,
            'official_timing_evidence': timing_evidence,
            'passed_points': sum(p['status'] == 'passed' for p in state.values()), 'planned_points': 27,
            'archived_attempts': sorted(p.name for p in (out / 'interrupted').iterdir())
                                 if (out / 'interrupted').is_dir() else [],
            'results': state, 'table': table, 'active_task_pids': task_processes(),
            'idle_devices': sorted(idle), 'other_process_occupied_devices': sorted(set(range(8)) - idle),
            'polls': polls}


try:
    if phase == 'repair_device':
        assert device_only and not task_processes(), 'Task processes still exist'
        label = 'r0-p2048-sentinel'
        assert list(state) == [label] and state[label]['reason'] == 'nonzero_exit'
        folder = out / label
        report = json.loads((folder / 'unitest/result.json').read_text())
        assert 'aclrtStreamWaitEvent submission gate returned 107000' in report['error']
        archive = out / 'interrupted' / (label + '-event-flag-' + uuid.uuid4().hex[:8])
        archive.mkdir(parents=True)
        (archive / 'point.json').write_text(json.dumps(state[label], indent=2) + '\n')
        folder.rename(archive / 'output')
        del state[label]
        save()
        phase = 'smoke'
    if phase == 'recover_matrix':
        archive_interruption()
        phase = 'matrix'
    if phase == 'repair_smoke':
        assert not task_processes(), 'Task processes still exist'
        label = 'r0-p2048-default'
        failed = [name for name, point in state.items() if point['status'] != 'passed']
        assert failed == [label] and state[label]['reason'] == 'result_validation_failed'
        folder = out / label
        evidence = '\n'.join(p.read_text(errors='replace')
                             for p in (folder / 'plog/debug/plog').glob('plog-569830_*.log'))
        assert 'HCCL_CONNECT_TIMEOUT' in evidence and 'value[60] is out of range[120, 7200]' in evidence
        archive = out / 'interrupted' / (label + '-invalid-timeout-' + uuid.uuid4().hex[:8])
        archive.mkdir(parents=True)
        (archive / 'point.json').write_text(json.dumps(state[label], indent=2) + '\n')
        (archive / 'state-before.json').write_text(json.dumps(state, indent=2) + '\n')
        folder.rename(archive / 'output')
        del state[label]
        save()
        phase = 'smoke'
    if phase == 'recover':
        archive = archive_interruption()
        result = summary('recovered')
        result['archive'] = str(archive)
    elif phase == 'report':
        result = summary('report')
    else:
        waiting = False
        interruptions = 0
        for repeat in range(1 if phase == 'smoke' else 3):
            for size in ((2048,) if phase == 'smoke' else (2048, 32768, 33280)):
                engines = ['sentinel', 'default', 'aiv_only']
                engines = engines[repeat:] + engines[:repeat]
                for engine in engines:
                    while True:
                        try:
                            completed = run_point(repeat, size, engine)
                            break
                        except RuntimeError:
                            label = f'r{repeat}-p{size}-{engine}'
                            point = state.get(label, {})
                            if point.get('status') != 'interrupted' or point.get('reason') != 'foreign_process_detected':
                                raise
                            archive_interruption()
                            interruptions += 1
                            if interruptions >= 10:
                                completed = False
                                break
                    if not completed:
                        waiting = True
                        break
                if waiting:
                    break
            if waiting:
                break
        result = summary('waiting_for_idle' if waiting else 'complete')
    print(json.dumps(result))
except Exception as error:
    print(json.dumps({'status': 'failed', 'phase': phase, 'root': str(work),
                      'error': str(error)[:400], 'completed_points': len(state)}), file=sys.stderr)
    raise SystemExit(1) from None
