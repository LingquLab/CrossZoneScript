"""在空闲窗口运行三轮 UniTest correctness，保留全部采集并汇总最后一轮的阶段。"""
import fcntl
import hashlib
import json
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
assert phase in ('smoke', 'matrix', 'report', 'repair_cli')
manifest = json.loads((root / 'manifest.json').read_text())
assert manifest['revision'] == sys.argv[3]
assert manifest['profile_off_byte_identical']
for artifact in manifest['artifacts'].values():
    assert hashlib.sha256(Path(artifact['path']).read_bytes()).hexdigest() == artifact['sha256']
install = Path(manifest['install'])
sys.path.insert(0, str(root / 'source/tools/profiling/python'))
from tilexr_profiling.pairing import load_profile_run

out = root / 'results'
out.mkdir(exist_ok=True)
state_file = out / 'state.json'
state = json.loads(state_file.read_text()) if state_file.exists() else {}
lock = (root / 'run.lock').open('a')
if phase != 'report':
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
deadline = time.monotonic() + 950
clock_basis = 'CANN dav-c310 SYS_CNT nominal 1GHz product rule; stage ratios primary; no cross-rank calibration'
clock = {'cycles_per_us': 1000.0, 'clock_basis': clock_basis, 'max_workspace_bytes': 64 * 1024 * 1024}
options = root / 'internal-options.json'
options.write_text(json.dumps(clock) + '\n')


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
            if any(a.startswith(str(install) + '/') or a == str(root / 'profile_runner.py') for a in argv):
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


def analyze(folder, peer_bytes):
    report = json.loads((folder / 'unitest/result.json').read_text())
    assert report['status'] == 'passed' and report['case']['backend'] == 'memory_sentinel'
    assert report['last_passed_checkpoint'] == 3 and len(report['checkpoints']) == 3
    assert len(report['phases']['release']) == 8
    assert all(x['status'] == 'passed' for x in report['phases']['release'].values())
    all_records = sorted((folder / 'unitest/internal-captures').glob('*/rank-*.records.bin'))
    assert len(all_records) == 24
    invocations = json.loads((folder / 'unitest/rank-0-captures.json').read_text())
    assert len(invocations) == 3 and [x['iteration'] for x in invocations] == [1, 2, 3]
    invocation_summaries = []
    for invocation in invocations:
        records = [folder / 'unitest/internal-captures' / invocation['capture_uuid'] / f'rank-{rank}.records.bin'
                   for rank in range(8)]
        run = load_profile_run(Path(manifest['artifacts']['mapping']['path']), records)
        assert run.capture_id == invocation['capture_uuid']
        assert run.status == 'complete' and run.dropped_record_count == 0 and run.overflowed_stream_count == 0
        capture_lanes = [lane for launch in run.launches for lane in launch.lanes]
        assert {lane.stream_id for lane in capture_lanes} == {(rank << 16) | core for rank in range(8) for core in range(8)}
        totals = []
        for lane in capture_lanes:
            assert len(lane.records) <= (44 if peer_bytes > 32768 else 26)
            total = [x for x in lane.samples if x.name == 'kernel_total']
            assert len(total) == 1
            if lane.core:
                totals.append((total[0].raw_end-total[0].raw_start)/1000)
        invocation_summaries.append({'iteration': invocation['iteration'], 'capture_id': run.capture_id,
                                     'complete': True, 'lanes': 64, 'dropped': 0,
                                     'remote_total_nominal_us': distribution(totals)})
    # 循环结束后的 run 是第三轮，首两轮的完整记录和汇总仍保留。
    assert run.status == 'complete' and run.dropped_record_count == 0 and run.overflowed_stream_count == 0
    lanes = [lane for launch in run.launches for lane in launch.lanes]
    assert {lane.stream_id for lane in lanes} == {(rank << 16) | core for rank in range(8) for core in range(8)}
    detailed = []
    expected_tiles = 2 if peer_bytes > 32768 else 1
    send_tile_bytes = 33280 if peer_bytes == 33280 and manifest.get('merged_tail_send', False) else 32768
    expected_send_tiles = (peer_bytes + send_tile_bytes - 1) // send_tile_bytes
    stage_names = ('send_all', 'restore_setup', 'receive_all', 'send_load', 'send_store',
                   'ready_wait', 'marker_sample', 'ready_reduce', 'receive_load', 'output_restore')
    for lane in lanes:
        assert len(lane.records) <= (44 if expected_tiles == 2 else 26), 'Bounded marker count exceeded'
        total = [x for x in lane.samples if x.name == 'kernel_total']
        assert len(total) == 1 and total[0].raw_end > total[0].raw_start
        total_cycles = total[0].raw_end - total[0].raw_start
        stages = {}
        for name in stage_names:
            samples = [s for s in lane.samples if s.name == name]
            cycles = sum(s.raw_end - s.raw_start for s in samples)
            stages[name] = {'cycles': cycles, 'nominal_us': cycles / 1000,
                            'share': cycles / total_cycles, 'intervals': len(samples)}
        tiles = []
        for tile in range(expected_tiles):
            samples = [s for s in lane.samples if s.instance_id == tile]
            row = {'tile': tile, 'bytes': min(32768, peer_bytes - tile * 32768),
                   'send_bytes': min(send_tile_bytes, peer_bytes - tile * send_tile_bytes) if tile < expected_send_tiles else 0}
            for name in ('send_load', 'send_store', 'ready_wait', 'marker_sample', 'ready_reduce', 'receive_load', 'output_restore'):
                values = [s for s in samples if s.name == name]
                expected = tile < expected_send_tiles if name.startswith('send_') else lane.core != 0
                if expected:
                    assert values, f'Missing {name} on rank {lane.rank} lane {lane.core} tile {tile}'
                if name not in ('marker_sample', 'ready_reduce'):
                    assert len(values) == int(expected)
                row[name] = {'cycles': sum(s.raw_end-s.raw_start for s in values), 'intervals': len(values)}
            assert row['marker_sample']['intervals'] == row['ready_reduce']['intervals']
            assert row['marker_sample']['intervals'] in ((1, 2) if lane.core != 0 else (0,))
            tiles.append(row)
        detailed.append({'rank': lane.rank, 'lane': lane.core, 'peer': lane.rank ^ lane.core,
                         'total_cycles': total_cycles, 'total_nominal_us': total_cycles / 1000,
                         'stages': stages, 'tiles': tiles})
    remote = [lane for lane in detailed if lane['lane'] != 0]
    stages = {name: {'nominal_us': distribution(lane['stages'][name]['nominal_us'] for lane in remote),
                     'share': distribution(lane['stages'][name]['share'] for lane in remote)} for name in stage_names}
    tiles = []
    for tile in range(expected_tiles):
        row = {'tile': tile, 'bytes': min(32768, peer_bytes - tile * 32768),
               'send_bytes': min(send_tile_bytes, peer_bytes - tile * send_tile_bytes) if tile < expected_send_tiles else 0}
        for name in ('send_load', 'send_store', 'ready_wait', 'marker_sample', 'ready_reduce', 'receive_load', 'output_restore'):
            row[name] = {'nominal_us': distribution(lane['tiles'][tile][name]['cycles'] / 1000 for lane in remote),
                         'intervals': distribution(lane['tiles'][tile][name]['intervals'] for lane in remote)}
        tiles.append(row)
    (folder / 'lane-summary.json').write_text(json.dumps(detailed, indent=2) + '\n')
    return {'status': 'passed', 'peer_bytes': peer_bytes, 'ranks': 8, 'lanes': 64,
            'captures': 3, 'records_files': 24, 'stage_capture_iteration': 3,
            'invocations': invocation_summaries,
            'capture_id': run.capture_id, 'dropped_records': 0, 'complete': True,
            'remote_total_nominal_us': distribution(lane['total_nominal_us'] for lane in remote),
            'self_total_nominal_us': distribution(lane['total_nominal_us'] for lane in detailed if lane['lane'] == 0),
            'stages': stages, 'tiles': tiles,
            'slowest_lane': max(remote, key=lambda lane: lane['total_cycles'])}


def archive(label):
    assert not task_processes()
    assert state[label]['status'] == 'interrupted' and state[label]['reason'] == 'foreign_process_detected'
    destination = out / 'interrupted' / (label + '-' + uuid.uuid4().hex[:8])
    destination.mkdir(parents=True)
    (destination / 'point.json').write_text(json.dumps(state[label], indent=2) + '\n')
    (out / label).rename(destination / 'output')
    del state[label]
    save()


def run_point(repeat, size):
    label = f'r{repeat}-p{size}'
    if label in state:
        assert state[label]['status'] == 'passed', 'Inspect the previous failure before resuming'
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
    case = {2048: 'alltoall_mem_sentinel', 32768: 'alltoall_mem_sentinel_32k',
            33280: 'alltoall_mem_sentinel_32k_tail'}[size]
    command = [str(install / 'bin/tilexr-unitest'), '--case', str(install / 'share/tilexr-unitest/cases' / (case + '.json')),
               '--devices', '0,1,2,3,4,5,6,7', '--target', 'npu', '--mode', 'correctness',
               '--iterations', '3', '--check-schedule', 'every_iteration', '--profiling',
               '--profiling-tool', 'internal', '--profiling-options-file', str(options),
               '--init-timeout', '60', '--timeout', '60', '--exit-timeout', '60',
               '--output-dir', str(folder / 'unitest')]
    (folder / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
    env = dict(os.environ)
    for name in list(env):
        if name.startswith('TILEXR_PROFILING_') or name == 'TILEXR_KERNEL_VARIANT':
            env.pop(name)
    lib = next(install.rglob('libtilexr-collectives.so')).parent
    env.update(ASCEND_RT_VISIBLE_DEVICES='0,1,2,3,4,5,6,7', ASCEND_GLOBAL_LOG_LEVEL='2',
               ASCEND_PROCESS_LOG_PATH=str(folder / 'plog'),
               PYTHONPATH=str(root / 'source/tools/profiling/python'))
    env['LD_LIBRARY_PATH'] = ':'.join([str(lib), '/usr/local/Ascend/driver/lib64/driver',
        '/usr/local/Ascend/driver/lib64/common', '/usr/local/Ascend/driver/lib64', env.get('LD_LIBRARY_PATH', '')])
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
                foreign = {pid for pid in owners - owned.keys() if Path(f'/proc/{pid}').exists()}
                if foreign:
                    reason = 'foreign_process_detected'
                    (folder / 'foreign-processes.json').write_text(json.dumps(sorted(foreign)))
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
            archive(label)
            return None
        raise RuntimeError(label + ': ' + state[label]['reason'])
    try:
        state[label] = analyze(folder, size)
    except Exception:
        state[label] = {'status': 'failed', 'reason': 'profile_validation_failed', 'exit': 0}
        save()
        raise
    save()
    return True


try:
    if phase == 'repair_cli':
        assert not task_processes()
        label = 'r0-p2048'
        assert list(state) == [label] and state[label]['reason'] == 'nonzero_exit'
        folder = out / label
        assert not (folder / 'unitest/result.json').exists()
        assert 'Memory AllToAll supports NPU execution and msprof profiling' in (folder / 'controller.log').read_text()
        destination = out / 'interrupted' / (label + '-cli-preflight-' + uuid.uuid4().hex[:8])
        destination.mkdir(parents=True)
        (destination / 'point.json').write_text(json.dumps(state[label], indent=2) + '\n')
        folder.rename(destination / 'output')
        del state[label]
        save()
        phase = 'smoke'
    waiting = False
    if phase != 'report':
        interruptions = 0
        for repeat in range(1 if phase == 'smoke' else 3):
            for size in ((2048,) if phase == 'smoke' else (2048, 32768, 33280)):
                while True:
                    completed = run_point(repeat, size)
                    if completed is not None:
                        break
                    interruptions += 1
                    if interruptions >= 10:
                        completed = False
                        break
                if not completed:
                    waiting = True
                    break
            if waiting:
                break
    idle, _ = occupancy()
    print(json.dumps({'status': 'waiting_for_idle' if waiting else 'complete' if phase != 'report' else 'report',
                      'revision': manifest['revision'], 'root': str(root), 'clock_basis': clock_basis,
                      'unitest_revision': manifest.get('unitest_revision', manifest['revision']),
                      'capture_scope': '3 correctness iterations in one communicator; detailed summary last iteration; first/successful poll samples only, not full poll counts; instrumentation included; not device-time performance',
                      'passed_points': sum(p['status'] == 'passed' for p in state.values()), 'planned_points': 9,
                      'results': state, 'active_task_pids': task_processes(), 'idle_devices': sorted(idle),
                      'other_process_occupied_devices': sorted(set(range(8)) - idle)}))
except Exception as error:
    print(json.dumps({'status': 'failed', 'phase': phase, 'root': str(root),
                      'error': str(error)[:500], 'completed_points': len(state)}), file=sys.stderr)
    raise SystemExit(1) from None
