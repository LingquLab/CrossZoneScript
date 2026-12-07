"""在八卡空闲窗口运行现有正确性及 UniTest 性能用例，检测到其他进程时停止本次运行。"""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


root = Path(sys.argv[1]).resolve()
phase = sys.argv[2]
assert phase in ('correctness', 'perf')
manifest = json.loads((root / 'manifest.json').read_text())
assert manifest['root'] == str(root)
for artifact in manifest['files'].values():
    assert hashlib.sha256(Path(artifact['kernel']).read_bytes()).hexdigest() == artifact['kernel_sha256']
output = root / 'results'
output.mkdir(exist_ok=True)
state_file = output / 'state.json'
state = json.loads(state_file.read_text()) if state_file.exists() else {}
deadline = time.monotonic() + 1050
polls = 0


def save():
    temporary = state_file.with_suffix('.tmp')
    temporary.write_text(json.dumps(state, indent=2) + '\n')
    temporary.replace(state_file)


def occupancy():
    global polls
    polls += 1
    result = subprocess.run(['npu-smi', 'info'], capture_output=True, text=True, timeout=12)
    (output / 'occupancy-latest.log').write_text(result.stdout + result.stderr)
    present = {int(value) for value in re.findall(r'^\|\s*(\d+)\s*\|\s*Ascend950', result.stdout, re.M)}
    assert result.returncode == 0 and present == set(range(8)), 'Device visibility is unknown'
    idle = {int(value) for value in re.findall(r'No running processes found in NPU (\d+)\b', result.stdout)}
    owners = {int(pid) for _, pid in re.findall(r'^\|\s*(\d+)\s*\|\s*(\d+)\s*\|', result.stdout, re.M)}
    return idle == present, owners


def descendants(pid):
    text = subprocess.check_output(['ps', '-eo', 'pid=,ppid='], text=True, timeout=5)
    links = [tuple(map(int, row.split())) for row in text.splitlines()]
    owned = {pid}
    while True:
        expanded = owned | {child for child, parent in links if parent in owned}
        if expanded == owned:
            return owned
        owned = expanded


def run_point(label, command, environment, kind):
    if label in state:
        assert state[label]['status'] == 'passed', 'A previous failed point requires diagnosis'
        return True
    consecutive = 0
    while time.monotonic() < deadline:
        idle, _ = occupancy()
        consecutive = consecutive + 1 if idle else 0
        if consecutive == 2:
            break
        time.sleep(5)
    if consecutive < 2:
        return False
    folder = output / label
    assert not folder.exists(), 'Unfinished output must be inspected before resuming'
    folder.mkdir()
    run_environment = dict(environment, ASCEND_PROCESS_LOG_PATH=str(folder / 'plog'))
    started = time.monotonic()
    reason = ''
    with (folder / 'controller.log').open('wb') as log:
        process = subprocess.Popen(command(folder), env=run_environment, cwd=folder,
                                   stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        owned = {process.pid}
        try:
            while process.poll() is None:
                owned.update(descendants(process.pid))
                _, owners = occupancy()
                owned.update(descendants(process.pid))
                foreign = {pid for pid in owners - owned if Path(f'/proc/{pid}').exists()}
                if foreign:
                    reason = 'foreign_process_detected'
                    break
                if time.monotonic() - started > 210:
                    reason = 'test_timeout'
                    break
                time.sleep(2)
        finally:
            if process.poll() is None:
                # 控制器接收 SIGINT 后关闭自己创建的 worker；不向其他用户进程发信号。
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
    if reason:
        state[label] = {'status': 'interrupted', 'reason': reason, 'exit': process.returncode}
        save()
        raise RuntimeError(reason + '; inspect saved output before resuming')
    assert process.returncode == 0, f'{label} failed with exit {process.returncode}'
    point = {'status': 'passed', 'exit': 0, 'kind': kind}
    if kind == 'dedicated':
        point.update(rounds=300, ranks=8)
    else:
        report = json.loads((folder / 'unitest' / 'result.json').read_text())
        assert report['status'] == 'passed'
        if kind == 'correctness':
            checkpoints = report['checkpoints']
            assert len(checkpoints) == 300 and report['last_passed_checkpoint'] == 300
            for rank in map(str, range(8)):
                seeds = [item['validate'][rank]['data']['checks'][0]['seed'] for item in checkpoints]
                assert len(set(seeds)) == 300
            point.update(rounds=300, ranks=8)
        else:
            measurement = report['measurement']
            assert measurement['method'] == 'acl_event'
            assert (measurement['warmup'], measurement['iterations'], measurement['batches']) == (30, 300, 3)
            assert set(measurement['per_rank']) == set(map(str, range(8)))
            point.update(rank0_us=measurement['per_rank']['0']['batch_average_summary']['mean_us'],
                         cross_rank=measurement['rank_median_batch_average_us'], batches=3,
                         independent_run=int(label.split('-')[1]))
    state[label] = point
    save()
    return True


def environment_for(name):
    install = root / (name + '-install')
    lib = next(install.rglob('libtilexr-collectives.so')).parent
    env = dict(os.environ, ASCEND_RT_VISIBLE_DEVICES='0,1,2,3,4,5,6,7', ASCEND_GLOBAL_LOG_LEVEL='2')
    env['LD_LIBRARY_PATH'] = ':'.join([str(lib), '/usr/local/Ascend/driver/lib64/driver',
                                     '/usr/local/Ascend/driver/lib64/common', '/usr/local/Ascend/driver/lib64',
                                     env.get('LD_LIBRARY_PATH', '')])
    for variable in ('TILEXR_KERNEL_VARIANT', 'TILEXR_PROFILING_OUTPUT_DIR'):
        env.pop(variable, None)
    return install, env


def unitest_command(install, case, mode):
    common = [str(install / 'bin/tilexr-unitest'), '--case', case, '--devices', '0,1,2,3,4,5,6,7',
              '--target', 'npu', '--mode', mode, '--no-profiling', '--init-timeout', '60',
              '--timeout', '60', '--exit-timeout', '60']
    if mode == 'correctness':
        common += ['--iterations', '300', '--check-schedule', 'every_iteration']
    else:
        common += ['--timing', 'acl_event', '--warmup', '30', '--iterations', '300', '--batches', '3']
    return lambda folder: common + ['--output-dir', str(folder / 'unitest')]


try:
    waiting = False
    candidate, candidate_env = environment_for('candidate')
    if phase == 'correctness':
        points = []
        for size in (512, 2048, 32768, 33280, 1048576):
            command = lambda folder, size=size: [sys.executable, str(root / 'ranks.py'),
                str(candidate / 'bin/test_alltoall_mem_sentinel'), str(size), str(folder)]
            points.append((f'dedicated-{size}', command, candidate_env, 'dedicated'))
        for case in ('alltoall_mem_sentinel', 'alltoall_mem_sentinel_32k', 'alltoall_mem_sentinel_32k_tail'):
            case_path = str(candidate / 'share/tilexr-unitest/cases' / (case + '.json'))
            points.append((f'correctness-{case}', unitest_command(candidate, case_path, 'correctness'),
                           candidate_env, 'correctness'))
    else:
        assert sum(item['status'] == 'passed' and item['kind'] in ('correctness', 'dedicated')
                   for item in state.values()) == 8, 'Correctness matrix must pass before performance'
        points = []
        for repeat in range(3):
            for case in ('alltoall_mem_sentinel', 'alltoall_mem_sentinel_32k', 'alltoall_mem_sentinel_32k_tail'):
                order = ('baseline', 'candidate') if repeat % 2 == 0 else ('candidate', 'baseline')
                for name in order:
                    install, env = environment_for(name)
                    case_path = str(install / 'share/tilexr-unitest/cases' / (case + '.json'))
                    points.append((f'perf-{repeat}-{case}-{name}', unitest_command(install, case_path, 'perf'), env, 'perf'))
            points.append((f'perf-{repeat}-daf-candidate', unitest_command(candidate,
                           'alltoall_mem_daf', 'perf'), candidate_env, 'perf'))
    for point in points:
        if not run_point(*point):
            waiting = True
            break
    print(json.dumps({'root': str(root), 'phase': phase, 'status': 'waiting_for_idle' if waiting else 'complete',
                      'candidate': manifest['candidate_revision'], 'baseline': manifest['baseline_revision'],
                      'completed_points': len(state), 'polls': polls,
                      'results': state}))
except Exception as error:
    print(json.dumps({'root': str(root), 'phase': phase, 'status': 'failed',
                      'error': str(error)[:500], 'completed_points': len(state)}), file=sys.stderr)
    raise SystemExit(1) from None
