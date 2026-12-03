"""Run a pinned AllGather binary with explicit rank mapping and retain correctness evidence."""
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import time


def inspect_csv(path, input_bytes, iterations):
    with path.open(newline='') as source:
        rows = list(csv.DictReader(source))
    assert len(rows) == 1
    row = rows[0]
    assert (row['op'], row['dtype'], int(row['ranks']), int(row['bytes']), int(row['count']), int(row['iters'])) == ('allgather', 'int32', 16, input_bytes, input_bytes // 4, iterations)
    latency = float(row['avg(us)'])
    assert math.isfinite(latency) and latency > 0
    assert row['min(us)'] == row['max(us)'] == 'N/A'
    assert int(row['errors']) == 0
    return {'average_host_us': latency, 'algorithm_bandwidth_GBps': float(row['algbw(GB/s)']), 'correctness_errors': 0, 'execution_result_valid': True, 'correctness_validated': True}


WORK = Path(__file__).resolve().parent
ROOT = WORK.parent
INSTALL = ROOT / 'tilexr-25ea3197-build-1/install-2'
binary = INSTALL / 'bin/tilexr_collective_perf'
assert hashlib.sha256(binary.read_bytes()).hexdigest() == 'b7859439485905676fee1e3101964ab77f2347d8083aa4ae14add55b2d4263fd'
configuration = json.loads((WORK / 'config.json').read_text())
input_bytes = configuration['payload']['input_bytes']
assert configuration['payload']['datatype'] == 'int32' and input_bytes in (4096, 6291456, 12582912)
rank = int(os.environ['OMPI_COMM_WORLD_RANK'])
local_rank = int(os.environ['OMPI_COMM_WORLD_LOCAL_RANK'])
assert 0 <= rank < 16 and local_rank == rank % 8 and int(os.environ['OMPI_COMM_WORLD_SIZE']) == 16
iterations, warmup = (3, 1) if input_bytes == 4096 else (50, 5)
record = {'rank': rank, 'local_rank': local_rank, 'size': 16, 'test_exit': None, 'correctness_requested': True, 'accelerator': 'multi_jetty_39qp_sdma', 'timing_scope': 'TileXR batch host elapsed', 'datatype': 'int32', 'input_bytes_per_rank': input_bytes, 'output_bytes_per_rank': input_bytes * 16, 'iterations': iterations, 'warmup': warmup, 'source_revision': '25ea3197d3847a2f101e3e53c01bfc6b7b512a47', 'comm_domain': 61, 'shared_qp_count': 39, 'kernel_variant': 'urma_jetty_peers_allgather'}
csv_path = WORK / ('result-rank-' + str(rank) + '.csv')
command = [str(binary), '--op', 'allgather', '--min-bytes', str(input_bytes), '--max-bytes', str(input_bytes), '--datatype', 'int32', '--rank-size', '16', '--rank', str(rank), '--device-id', str(local_rank), '--comm-mode', 'shared-qp', '--comm-domain', '61', '--check', '1', '--batch-timing', '1', '--iters', str(iterations), '--warmup-iters', str(warmup), '--csv', str(csv_path)]
child_env = {key: value for key, value in os.environ.items() if not key.startswith('TILEXR_')}
child_env.update(TILEXR_ENABLE_UDMA='1', TILEXR_ENABLE_SDMA='1', TILEXR_ENABLE_CREDIT_IPC='1', TILEXR_UDMA_SHARED_QP_COUNT='39', TILEXR_KERNEL_VARIANT='urma_jetty_peers_allgather', TILEXR_COMM_ID='4.30.108.8:29900')
child_env['LD_LIBRARY_PATH'] = str(INSTALL / 'lib64') + ':' + child_env.get('LD_LIBRARY_PATH', '')
stdout_path = WORK / ('tilexr-rank-' + str(rank) + '.stdout')
stderr_path = WORK / ('tilexr-rank-' + str(rank) + '.stderr')
try:
    with stdout_path.open('wb') as out, stderr_path.open('wb') as err:
        log_directory = WORK / ('native-logs-rank-' + str(rank))
        log_directory.mkdir(mode=0o700)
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
    if record['test_exit'] == 0:
        # Native main validates the receive buffer on every rank and fails on local errors.
        record['correctness_validated'] = True
        if rank == 0:
            record.update(inspect_csv(csv_path, input_bytes, iterations))
except Exception as error:
    record['validation_error_class'] = type(error).__name__
    record['test_exit'] = 86
finally:
    (WORK / ('rank-' + str(rank) + '.json')).write_text(json.dumps(record))
raise SystemExit(record['test_exit'] if record['test_exit'] is not None else 1)
