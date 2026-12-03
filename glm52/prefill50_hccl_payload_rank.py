"""Measure one actual prefill payload with AICPU TS and explicit correctness checks."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time


def inspect_root_output(text, output_bytes):
    rows = [line.split()[:20] for line in text.splitlines() if re.match(r'^\s*' + str(output_bytes) + r'\s+', line)][:3]
    markers = {key: key in text.lower() for key in ('success', 'failed', 'mismatch', 'out of bounds')}
    headers = [line.strip()[:250] for line in text.splitlines() if 'time' in line.lower() and ('bw' in line.lower() or 'count' in line.lower())][:3]
    final_labels = {re.sub(r'[^a-z]', '', line.split()[-1].lower()) for line in headers}
    numeric_check_column = bool(final_labels & {'error', 'errors', 'wrong', 'check', 'checkresult', 'result'})
    checks = [row[-1].lower() in ('success', 'pass', 'ok') or numeric_check_column and row[-1] == '0' for row in rows]
    return {'numeric_result_rows': rows, 'result_headers': headers, 'result_markers': markers, 'execution_result_valid': bool(rows) and not markers['failed'] and not markers['mismatch'], 'correctness_validated': bool(rows) and all(checks)}


WORK = Path(__file__).resolve().parent
ROOT = WORK.parent
binary = ROOT / 'hccltest-build-1/src/bin/all_gather_test'
assert hashlib.sha256(binary.read_bytes()).hexdigest() == 'e76c5ed9dfe459be781b7b257e1ac4457e44a4b20f8b9b31fcdffa7a501932ee'
configuration = json.loads((WORK / 'config.json').read_text())
payload = configuration['payload']
assert (payload['datatype'], payload['input_bytes']) in (('fp8e4m3', 6291456), ('bfp16', 6291456), ('bfp16', 12582912))
output_bytes = payload['input_bytes'] * 16
rank = int(os.environ['OMPI_COMM_WORLD_RANK'])
local_rank = int(os.environ['OMPI_COMM_WORLD_LOCAL_RANK'])
record = {'rank': rank, 'local_rank': local_rank, 'size': int(os.environ['OMPI_COMM_WORLD_SIZE']), 'test_exit': None, 'correctness_requested': True, 'accelerator': 'aicpu_ts', 'timing_scope': 'hccltest host elapsed (-t 0)', 'datatype': payload['datatype'], 'input_bytes_per_rank': payload['input_bytes'], 'output_bytes_per_rank': output_bytes, 'warmup': 5, 'iterations': 50, 'hccl_connect_timeout': os.environ.get('HCCL_CONNECT_TIMEOUT'), 'hccl_exec_timeout': os.environ.get('HCCL_EXEC_TIMEOUT')}
assert record['hccl_connect_timeout'] == '180' and record['hccl_exec_timeout'] == '180'
command = [str(binary), '-b', str(output_bytes), '-e', str(output_bytes), '-d', payload['datatype'], '-p', '8', '-w', '5', '-n', '50', '-c', '1', '-t', '0', '-a', 'aicpu_ts']
stdout_path = WORK / ('hccl-rank-' + str(rank) + '.stdout')
stderr_path = WORK / ('hccl-rank-' + str(rank) + '.stderr')
try:
    with stdout_path.open('wb') as out, stderr_path.open('wb') as err:
        log_directory = WORK / ('native-logs-rank-' + str(rank))
        log_directory.mkdir(mode=0o700)
        child_env = os.environ.copy()
        child_env['ASCEND_PROCESS_LOG_PATH'] = str(log_directory)
        child = subprocess.Popen(command, stdout=out, stderr=err, stdin=subprocess.DEVNULL, env=child_env)
        record.update(native_pid=child.pid, started_unix=time.time(), command=command)
        (WORK / ('rank-' + str(rank) + '.json')).write_text(json.dumps(record))
        try:
            record['test_exit'] = child.wait(timeout=230)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)
            record['test_exit'] = 124
    record['native_test_exit'] = record['test_exit']
    text = stdout_path.read_text(errors='replace')
    record['reported_failure'] = any(word in text.lower() for word in ('failed', 'mismatch', 'invalid data', 'hccl interface return err', 'this is an error'))
    if record['test_exit'] == 0 and record['reported_failure']:
        record['test_exit'] = 86
    if rank == 0:
        record.update(inspect_root_output(text, output_bytes))
        if record['test_exit'] == 0 and not (record['execution_result_valid'] and record['correctness_validated']):
            record['test_exit'] = 86
finally:
    (WORK / ('rank-' + str(rank) + '.json')).write_text(json.dumps(record))
raise SystemExit(record['test_exit'] if record['test_exit'] is not None else 1)
