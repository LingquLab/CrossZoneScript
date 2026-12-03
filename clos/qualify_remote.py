"""在确认空闲且可见编号映射准确后，只执行一次 14/15 的官方 AIV-only 资格验证。"""

import base64
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import traceback


def main(args):
    session = Path('/home/c00996840/ai/TileXR/validation/c9791fa9-c47b-4bfc-85f4-4493217b2fbe')
    prior = session / 'qualification-1415-once'
    prior_result = json.loads((prior / 'result.json').read_text())
    prior_text = (prior / 'hccl.log').read_text()
    assert prior_result['exit_code'] == 0 and prior_result['success_rows'] == 0
    assert 'HcclGetRootInfo failed' in prior_text and len(prior_text.encode()) == 185
    root = session / 'qualification-1415-connect120-once'
    root.mkdir(exist_ok=False)
    env = dict(os.environ)
    env.update(json.loads((session / args['build_run_id'] / 'run-env.json').read_text()))
    env.update(json.loads((session / args['mpi_run_id'] / 'mpi-env.json').read_text()))
    env.update(ASCEND_RT_VISIBLE_DEVICES='14,15', HCCL_CONNECT_TIMEOUT='120', HCCL_EXEC_TIMEOUT='60',
               ASCEND_GLOBAL_LOG_LEVEL='3', ASCEND_PROCESS_LOG_PATH=str(root / 'plog'))
    env.pop('ASCEND_VISIBLE_DEVICES', None)
    mpi = json.loads((session / args['mpi_run_id'] / 'result.json').read_text())
    result = {'status': 'FAIL', 'root': str(root), 'devices': [14, 15],
              'mode': 'aiv_only', 'workload_started': False, 'cleanup_unconfirmed': False,
              'prerequisite_fix': 'HCCL_CONNECT_TIMEOUT corrected from invalid 60 to valid 120; prior RootInfo configuration rejection ran no collective',
              'prior_record': str(prior)}
    locks = []
    process = None
    try:
        for device in [14, 15]:
            lock = open('/tmp/tilexr-device-' + str(device) + '.lock', 'a+')
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locks.append(lock)
            occupancy = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, timeout=10)
            (root / ('pre-' + str(device) + '.log')).write_bytes(occupancy.stdout + occupancy.stderr)
            text = occupancy.stdout.decode(errors='replace')
            assert occupancy.returncode == 0 and not re.search(r'Process id\s*:', text, re.I)
            assert 'No process in device' in text or re.search(r'NPU ID\s*:\s*' + str(device) + r'\b', text)
        mapping_code = r'''import ctypes,json
acl=ctypes.CDLL('libascendcl.so',mode=ctypes.RTLD_GLOBAL)
assert acl.aclInit(None)==0
count=ctypes.c_uint32()
assert acl.aclrtGetDeviceCount(ctypes.byref(count))==0
mapping=[]
fn=getattr(acl,'aclrtGetDevicePhyIdByIndex',None)
if fn is None:
    fn=ctypes.CDLL('libruntime.so').rtGetDevicePhyIdByIndex
for index in range(count.value):
    physical=ctypes.c_uint32()
    assert fn(ctypes.c_uint32(index),ctypes.byref(physical))==0
    mapping.append(physical.value)
assert acl.aclFinalize()==0
print(json.dumps({'count':count.value,'physical_devices':mapping}))
assert count.value==2 and mapping==[14,15]
'''
        mapping = subprocess.run([sys.executable, '-c', mapping_code], capture_output=True, env=env, timeout=20)
        (root / 'mapping.log').write_bytes(mapping.stdout + mapping.stderr)
        result['mapping_exit'] = mapping.returncode
        result['mapping_evidence'] = mapping.stdout.decode(errors='replace')[-1200:]
        assert mapping.returncode == 0, 'visible_device_mapping_unconfirmed'
        command = [mpi['launcher'], '-launcher', 'fork', '-n', '2', mpi['hccl_test'],
                   '-a', 'aiv_only', '-p', '2', '-b', '8K', '-e', '8K', '-n', '1', '-w', '0',
                   '-d', 'fp32', '-o', 'sum', '-c', '2']
        result['command'] = command
        (root / 'request.json').write_text(json.dumps(result, indent=2))
        with (root / 'hccl.log').open('wb') as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, env=env,
                                       stdin=subprocess.DEVNULL, start_new_session=True)
            result.update(workload_started=True, pid=process.pid)
            try:
                process.wait(timeout=130)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
                    result['cleanup_unconfirmed'] = True
                raise RuntimeError('hccl_baseline_timeout_no_retry')
        text = (root / 'hccl.log').read_text(errors='replace')
        result['exit_code'] = process.returncode
        result['correctness_lines'] = [line[:500] for line in text.splitlines() if re.search(r'\bsuccess\b|\bfail\b|error|rank.*check|failed|invalid', line, re.I)][:15]
        successes = [line for line in text.splitlines() if re.search(r'\|\s*success\s*$', line, re.I)]
        result['success_rows'] = len(successes)
        if len(text.encode()) <= 2500:
            result['short_cli_output'] = text
        assert process.returncode == 0, 'hccl_nonzero_exit_no_retry'
        assert not re.search(r'hccl interface return err|hccl_op_base execute failed|\[ERROR\]|\|\s*fail(?:ed)?\s*$', text, re.I | re.M), 'hccl_error_no_retry'
        assert len(successes) >= 2, 'per_rank_correctness_not_confirmed_no_retry'
        result['status'] = 'PASS'
    except Exception as error:
        result.update(reason=str(error)[:1000], error_type=type(error).__name__)
        (root / 'failure.txt').write_text(traceback.format_exc())
    finally:
        result['post_occupancy'] = {}
        for device in [14, 15]:
            probe = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, timeout=10)
            (root / ('post-' + str(device) + '.log')).write_bytes(probe.stdout + probe.stderr)
            text = probe.stdout.decode(errors='replace')
            result['post_occupancy'][str(device)] = 'idle' if probe.returncode == 0 and 'No process in device' in text else 'busy_or_unknown'
        for lock in reversed(locks):
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()
    (root / 'result.json').write_text(json.dumps(result, indent=2))
    print('CZ_CLOS_RESULT ' + json.dumps(result), flush=True)
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main(json.loads(base64.urlsafe_b64decode(sys.argv[1]))))
