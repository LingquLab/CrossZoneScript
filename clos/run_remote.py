"""复查卡占用，串行运行固定构建的 AllGather；只清理本轮子进程并记录收尾证据。"""

import base64
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import traceback

SESSION_ROOT = Path('/home/c00996840/ai/TileXR/validation/c9791fa9-c47b-4bfc-85f4-4493217b2fbe')


def occupancy(device, destination):
    probe = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                           capture_output=True, timeout=10)
    text = probe.stdout.decode(errors='replace')
    destination.write_bytes(probe.stdout + probe.stderr)
    if probe.returncode != 0:
        return 'unknown'
    if re.search(r'Process id\s*:', text, re.IGNORECASE):
        return 'busy'
    if re.search(r'No process in device', text, re.IGNORECASE) or re.search(r'NPU ID\s*:\s*' + str(device) + r'\b', text):
        return 'idle'
    return 'unknown'


def main(args):
    build = SESSION_ROOT / args['build_run_id']
    manifest = json.loads((build / 'build-result.json').read_text())
    assert manifest['status'] == 'PASS' and manifest['revision'] == args['revision']
    root = SESSION_ROOT / args['run_id']
    root.mkdir(exist_ok=False)
    result = {'status': 'FAIL', 'phase': 'functional', 'root': str(root), 'revision': manifest['revision'],
              'sha256': manifest['sha256'], 'build_root': str(build), 'cases': []}
    env = dict(os.environ)
    env.update(json.loads((build / 'run-env.json').read_text()))
    env.update(TILEXR_ENABLE_IPC='1', TILEXR_ENABLE_UDMA='0', TILEXR_ENABLE_SDMA='0',
               TILEXR_ENABLE_CCU_BACKEND='0', TILEXR_ENABLE_CREDIT_IPC='0', TILEXR_LOG_LEVEL='INFO')
    for name in ['ASCEND_RT_VISIBLE_DEVICES', 'ASCEND_VISIBLE_DEVICES']:
        env.pop(name, None)
    env['LD_LIBRARY_PATH'] = str(build / 'memory-install/lib') + ':' + env['LD_LIBRARY_PATH']
    binary = build / 'memory-install/bin/tilexr_memory_demo'
    processes = []
    locks = []
    try:
        pair = args['devices']
        assert len(pair) == 2 and pair in [[14, 15], [11, 15], [7, 15]]
        for device in sorted(pair):
            lock = open('/tmp/tilexr-device-' + str(device) + '.lock', 'a+')
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locks.append(lock)
        for index, (force, elements) in enumerate(args['cases']):
            states = {str(device): occupancy(device, root / ('case-' + str(index) + '-pre-' + str(device) + '.log')) for device in pair}
            assert all(state == 'idle' for state in states.values()), 'devices_not_idle_' + json.dumps(states)
            env.update(TILEXR_IPC_FORCE_CLOS=str(force), TILEXR_DEMO_DEVICES=','.join(map(str, pair)),
                       TILEXR_COMM_ID='127.0.0.1:' + str(args['base_port'] + index * 2))
            processes = []
            logs = []
            case = {'devices': pair, 'force_clos': force, 'input_bytes_per_rank': elements * 4,
                    'rank_count': 2, 'kernel_aiv_per_rank': 8, 'pre_occupancy': states}
            result['cases'].append(case)
            started = time.monotonic()
            for rank in range(2):
                path = root / ('case-' + str(index) + '-rank-' + str(rank) + '.log')
                stream = path.open('wb')
                logs.append((path, stream))
                process = subprocess.Popen([str(binary), '2', str(rank), str(elements), '2', '0'],
                                           env=env, stdout=stream, stderr=subprocess.STDOUT,
                                           stdin=subprocess.DEVNULL, start_new_session=True)
                processes.append(process)
            case['rank_pids'] = [process.pid for process in processes]
            deadline = time.monotonic() + 70
            while any(process.poll() is None for process in processes):
                assert time.monotonic() < deadline, 'functional_case_timeout'
                if any(process.poll() not in [None, 0] for process in processes):
                    raise RuntimeError('rank_failed')
                time.sleep(0.2)
            case['exit_codes'] = [process.returncode for process in processes]
            case['wall_seconds'] = round(time.monotonic() - started, 3)
            case['ranks'] = []
            for rank, (path, stream) in enumerate(logs):
                stream.close()
                text = path.read_text(errors='replace')
                expected_path = 'IPC access path: CLOS (forced)' if force else 'IPC access path: Runtime default'
                errors = [line[:450] for line in text.splitlines() if re.search(r'ERROR|DATA MISMATCH|failed|cleanup incomplete', line, re.IGNORECASE)]
                record = {'rank': rank, 'device': pair[rank], 'path_log_confirmed': expected_path in text,
                          'device_argument_confirmed': 'deviceId=' + str(pair[rank]) in text,
                          'data_check_passed': 'TileXR peer memory DataCopy demo success' in text,
                          'stream_sync_passed': 'aclrtSynchronizeStream success' in text,
                          'destroy_passed': 'TileXRCommDestroy success' in text,
                          'stream_destroy_passed': 'aclrtDestroyStream success' in text,
                          'device_release_passed': 'aclrtResetDevice success' in text,
                          'finalize_passed': 'aclFinalize success' in text, 'errors': errors[:5]}
                case['ranks'].append(record)
                assert all(value for key, value in record.items() if key.endswith('_confirmed') or key.endswith('_passed')), 'rank_evidence_incomplete'
                assert not errors, 'rank_error_log'
            assert case['exit_codes'] == [0, 0]
            case['post_occupancy'] = {str(device): occupancy(device, root / ('case-' + str(index) + '-post-' + str(device) + '.log')) for device in pair}
            assert all(state == 'idle' for state in case['post_occupancy'].values()), 'post_occupancy_not_idle'
            case['status'] = 'PASS'
        help_text = subprocess.run(['npu-smi', 'info', '-h'], capture_output=True, timeout=10).stdout.decode(errors='replace')
        result['link_counter_help'] = [line.strip() for line in help_text.splitlines() if re.search(r'\bub\b|hccs|bandwidth|port|link|sio', line, re.IGNORECASE)][:30]
        result['status'] = 'PASS'
    except Exception as error:
        result.update(error_type=type(error).__name__, reason=str(error)[:1200])
        (root / 'failure.txt').write_text(traceback.format_exc())
        for process in processes:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
        deadline = time.monotonic() + 10
        for process in processes:
            if process.poll() is None:
                try:
                    process.wait(timeout=max(0.1, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
                    result['forced_exit_cleanup_unconfirmed'] = True
        result['rank_exit_codes'] = [process.poll() for process in processes]
        result['post_failure_occupancy'] = {str(device): occupancy(device, root / ('failure-post-' + str(device) + '.log')) for device in args['devices']}
        result['diagnostic'] = []
        for path in sorted(root.glob('case-*-rank-*.log')):
            selected = [line[:450] for line in path.read_text(errors='replace').splitlines() if re.search(r'ERROR|failed|CLOS|success|ret=', line, re.IGNORECASE)]
            first_errors = [line for line in selected if re.search(r'ERROR|failed|ret=207000', line, re.I)]
            result['diagnostic'].append({'log': path.name, 'first_errors': first_errors[:5], 'selected_tail': selected[-6:]})
    finally:
        for lock in reversed(locks):
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()
    (root / 'result.json').write_text(json.dumps(result, indent=2))
    print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main(json.loads(base64.urlsafe_b64decode(sys.argv[1]))))
