"""Execute the supplied AllToAll runtime and require full validation on every rank."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time

WORK = Path(__file__).resolve().parent
BENCH = WORK.parent
CASE = BENCH / 'case-96m16p-g8-1'
binary = BENCH / 'build-arbitrary-1/aiv_urma_tilexr'
configuration = json.loads((WORK / 'config.json').read_text())
assert hashlib.sha256(binary.read_bytes()).hexdigest() == '5215eec6ed3db5b8a98f4abc206cac65648c161f0271733f8626aeb039a70ea4'
rank = int(os.environ['OMPI_COMM_WORLD_RANK'])
local_rank = int(os.environ['OMPI_COMM_WORLD_LOCAL_RANK'])
assert 0 <= rank < 16 and local_rank == rank % 8 and int(os.environ['OMPI_COMM_WORLD_SIZE']) == 16
for name, expected in configuration['case_hashes'].items():
    assert hashlib.sha256((CASE / name).read_bytes()).hexdigest() == expected
path = CASE / ('rank-' + str(rank) + '.json')
cfg = json.loads(path.read_text())
assert cfg['comm0']['tilexr_rank'] == rank and cfg['comm0']['rank_range'] == [local_rank, local_rank]
record = {'rank': rank, 'local_rank': local_rank, 'size': 16, 'test_exit': None, 'logical_input_bytes_per_rank': 100663296, 'network_bytes_per_rank': 94371840, 'p2p_bytes_per_peer': 6291456, 'jetty_num': 13, 'receiver_rotation_wqes': 8, 'warmup_rounds': 5, 'measured_rounds': 50, 'timing_scope': 'native AllToAll device cycles; per-round participant maximum', 'correctness_validated': False, 'execution_result_valid': False}
child_env = {key: value for key, value in os.environ.items() if not key.startswith('TILEXR_')}
child_env.update(TILEXR_ENABLE_UDMA='1', TILEXR_ENABLE_SDMA='1', TILEXR_ENABLE_CREDIT_IPC='1', TILEXR_COMM_ID='4.30.108.8:30021', TILEXR_P2P_BARRIER_ADDR='4.30.108.8:30081', TILEXR_UDMA_ROOTINFO_PATH=str(CASE / 'hccl_rootinfo.json'), TILEXR_COMM_DOMAIN='61', TILEXR_WARMUP_ITERATIONS='5', TILEXR_MEASURED_ITERATIONS='50', TILEXR_LIGHTWEIGHT_MODE='0', TILEXR_UDMA_QP_ROUTE_SPEC=','.join(['port_count:2'] * 2 + ['port_count:6'] * 4))
stdout_path = WORK / ('benchmark-rank-' + str(rank) + '.stdout')
stderr_path = WORK / ('benchmark-rank-' + str(rank) + '.stderr')
record_path = WORK / ('rank-' + str(rank) + '.json')
record['clos_route_spec'] = child_env['TILEXR_UDMA_QP_ROUTE_SPEC']
try:
    logs = WORK / ('native-logs-rank-' + str(rank))
    logs.mkdir(mode=0o700)
    child_env['ASCEND_PROCESS_LOG_PATH'] = str(logs)
    with stdout_path.open('wb') as out, stderr_path.open('wb') as err:
        child = subprocess.Popen([str(binary), str(path)], cwd=CASE, stdin=subprocess.DEVNULL, stdout=out, stderr=err, env=child_env)
        record.update(native_pid=child.pid, started_unix=time.time())
        record_path.write_text(json.dumps(record))
        try:
            code = child.wait(timeout=230)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)
            code = 124
    record['native_test_exit'] = code
    record['test_exit'] = code
    if code == 0:
        stdout = stdout_path.read_text(errors='replace')
        stderr = stderr_path.read_text(errors='replace')
        assert 'write_bw_alltoall kernel validation passed' in stdout
        assert 'host_data_validation=full' in stdout and 'lightweight_mode=0' in stdout
        assert 'kernel validation failed' not in stdout + stderr
        validations = [(int(i), int(r), int(p)) for i, r, p in re.findall(r'ROUND_VALIDATION iteration=(\d+) round=(\d+) passed=(\d+)', stdout)]
        assert len(validations) == 50 and sorted(validations) == [(i, 0, 1) for i in range(50)]
        rows = []
        for line in stdout.splitlines():
            if re.search(r'PERF metric=alltoall[^\s]*write_bw(?:\s|$)', line):
                pairs = dict(re.findall(r'([A-Za-z_][A-Za-z0-9_]*)=([^\s]+)', line))
                assert pairs.get('timing') == 'device_cycles' and int(pairs['rank']) == rank
                assert int(pairs['warmup']) == 5 and int(pairs['iterations']) == 50 and int(pairs['rounds_per_launch']) == 1
                numbers = {}
                for key, value in pairs.items():
                    if re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?', value):
                        parsed = float(value)
                        assert math.isfinite(parsed)
                        numbers[key] = parsed
                rows.append(numbers)
        assert len(rows) == 1 if rank == 0 else len(rows) <= 1
        record.update(correctness_validated=True, execution_result_valid=True, validation_rounds=len(validations), native_performance_fields=rows[0] if rows else {})
except Exception as error:
    record.update(validation_error_class=type(error).__name__, test_exit=86)
finally:
    record['finished_unix'] = time.time()
    record_path.write_text(json.dumps(record))
raise SystemExit(record['test_exit'] if record['test_exit'] is not None else 1)
