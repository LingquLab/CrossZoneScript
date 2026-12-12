import base64
import concurrent.futures
import datetime
import json
from pathlib import Path
import shlex
import subprocess
import sys
import zlib

from preflight import Gateway, HOSTS

ROOT = '/runtime/tilexr-t4-bd222c03'
MASTER_SHARED = '/share/deepep-test-r207-fydzY3or/runtime/57/tilexr-t4-bd222c03'

GATE = r'''
import concurrent.futures
import json
import re
import subprocess
import sys
import time

def probe(device):
    try:
        result = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, text=True, timeout=7)
    except (OSError, subprocess.SubprocessError):
        return 'unknown'
    if result.returncode or result.stderr or not re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', result.stdout):
        return 'unknown'
    return 'busy' if re.search(r'Process id\s*:', result.stdout, re.I) else 'idle'

deadline = time.monotonic() + 120
stable = None
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    while time.monotonic() < deadline:
        states = list(pool.map(probe, range(8)))
        if 'unknown' in states:
            sys.exit('GATE_INDETERMINATE')
        if all(state == 'idle' for state in states):
            stable = stable if stable is not None else time.monotonic()
            if time.monotonic() - stable >= 60:
                print(json.dumps({'devices':states, 'stable_idle_seconds':round(time.monotonic() - stable, 1)}))
                break
        else:
            stable = None
        time.sleep(5)
    else:
        sys.exit('WAITING_IDLE_WINDOW_ENDED')
'''

SETUP = r'''
import hashlib
import json
from pathlib import Path
import socket
import sys

root = Path('/runtime/tilexr-t4-bd222c03')
shared = Path('/share/deepep-test-r207-fydzY3or/runtime/57/tilexr-t4-bd222c03')
sys.path.insert(0, str(root / 'source/tests/moonep_combine_ht/perf_suite/common'))
import benchmark
run_id = sys.argv[1]
run = root / 'runs' / run_id
run.mkdir(parents=True, exist_ok=False)
matrix = json.loads((root / 'results/t4-a1-a2-chunk1024-smoke/cases.json').read_text())
assert len(matrix['cases']) == 2 and {case['config'] for case in matrix['cases']} == {'A1', 'A2'}, 'MATRIX_CHANGED'
routes = run / 'routes.bin'
benchmark.generate_routes(routes, 64, 8192, 6, 256)
assert routes.stat().st_size == 64 * 8192 * 6, 'ROUTES_SIZE_MISMATCH'
ports = []
for port in range(34000, 35000):
    sockets = []
    try:
        for selected in (port, port + 209):
            sock = socket.socket()
            sock.bind(('7.248.102.57', selected))
            sockets.append(sock)
        ports.append(port)
        break
    except OSError:
        pass
    finally:
        for sock in sockets:
            sock.close()
assert ports, 'BOOTSTRAP_PORT_UNAVAILABLE'
config = {'run_id':run_id, 'revision':'d8569c6d2795211c192bb86f06045c24c54145c8', 'cases':matrix['cases'], 'comm_id':'7.248.102.57:' + str(ports[0]), 'domain':209,
          'warmup':5, 'rounds':20, 'world':64, 'routes':str(shared / 'runs' / run_id / 'routes.bin'), 'routes_sha256':hashlib.file_digest(routes.open('rb'), 'sha256').hexdigest(), 'launch':'bridge_per_node', 'timing':'acl_us'}
(run / 'run-config.json').write_text(json.dumps(config))
assert (shared / 'runs' / run_id / 'run-config.json').read_bytes() == (run / 'run-config.json').read_bytes(), 'MASTER_SHARED_PATH_MISMATCH'
print(json.dumps(config))
'''

WORKER = r'''
from argparse import Namespace
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import time

root = Path('/runtime/tilexr-t4-bd222c03')
shared = Path('/share/deepep-test-r207-fydzY3or/runtime/57/tilexr-t4-bd222c03')
run_id, server_text = sys.argv[1:3]
server = int(server_text)
assert 0 <= server < 8 and re.fullmatch(r't4-smoke-[0-9TZ-]+', run_id), 'RUN_BINDING_INVALID'
config = json.loads((shared / 'runs' / run_id / 'run-config.json').read_text())
assert config['run_id'] == run_id and config['world'] == 64, 'RUN_CONFIG_INVALID'
sys.path.insert(0, str(shared / 'source/tests/moonep_combine_ht/perf_suite/common'))
import benchmark
binary = root / 'install/bin/tilexr_combine_ht_test'
assert hashlib.file_digest(binary.open('rb'), 'sha256').hexdigest() == '0a4346b11c96ec0566ffcfb59cdd28ef25a763e861cbcb35bfceb97eb6ff4daf', 'BINARY_CHANGED'
assert hashlib.file_digest(Path(config['routes']).open('rb'), 'sha256').hexdigest() == config['routes_sha256'], 'ROUTES_CHANGED'
run = root / 'runs' / run_id
run.mkdir(parents=True, exist_ok=True)
lock = run / 'active.lock'
with lock.open('x') as output:
    output.write(str(os.getpid()))

def probe(device):
    result = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, text=True, timeout=7)
    assert result.returncode == 0 and not result.stderr and re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', result.stdout), 'NPU_STATE_INDETERMINATE'
    pids = [int(pid) for pid in re.findall(r'Process id\s*:\s*(\d+)', result.stdout, re.I)]
    return pids

def start_time(pid):
    return Path('/proc/' + str(pid) + '/stat').read_text().rsplit(')', 1)[1].split()[19]

processes = []
streams = []
failure = None
started = time.monotonic()
owned_remaining = 0
try:
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        assert not any(pool.map(probe, range(8))), 'FRESH_GATE_BUSY'
    args = Namespace(binary=binary, mode='inter-send', dispatch_ep=64, tokens=8192, hidden=7168, topk=6, experts=256,
                     warmup=5, rounds=20, verify='auto', routes=Path(config['routes']))
    commands = []
    for local in range(8):
        rank = server * 8 + local
        cases_file = run / ('rank-' + str(rank) + '.cases.txt')
        cases_file.write_text(''.join(' '.join(['--case-id', case['case_id'], *benchmark.case_override_args(args, case)]) + '\n' for case in config['cases']))
        argv = [*benchmark.rank_base_command(args, rank, local, config['domain']), '--batch-cases', str(cases_file)]
        env = os.environ.copy()
        env.update(TILEXR_TEST_RUN_ID=run_id, TILEXR_TEST_TASK_PATH=str(root), TILEXR_COMM_ID=config['comm_id'], TILEXR_ENABLE_UDMA='1',
                   TILEXR_UDMA_SHARED_QP_COUNT='24', TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT='16')
        log = run / ('rank-' + str(rank) + '.log')
        output = log.open('xb')
        streams.append(output)
        process = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        processes.append((rank, process, start_time(process.pid), log))
        commands.append({'rank':rank, 'device':local, 'argv':argv, 'pid':process.pid})
    (run / ('commands-server-' + str(server) + '.json')).write_text(json.dumps(commands))
    deadline = time.monotonic() + 240
    while any(process.poll() is None for _, process, _, _ in processes):
        if any(process.poll() not in (None, 0) for _, process, _, _ in processes):
            raise RuntimeError('RANK_EXITED_UNSUCCESSFULLY')
        if time.monotonic() >= deadline:
            raise TimeoutError('RANK_BATCH_TIMEOUT')
        time.sleep(0.2)
    assert all(process.returncode == 0 for _, process, _, _ in processes), 'RANK_EXITED_UNSUCCESSFULLY'
except Exception as exc:
    failure = type(exc).__name__ + ': ' + str(exc)[:250]
finally:
    for rank, process, identity, log in processes:
        if process.poll() is None:
            try:
                assert start_time(process.pid) == identity, 'OWNED_PID_CHANGED'
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    for rank, process, identity, log in processes:
        if process.poll() is None:
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                if start_time(process.pid) == identity:
                    os.killpg(process.pid, signal.SIGKILL)
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    owned_remaining += 1
    for output in streams:
        output.close()
    if owned_remaining == 0:
        lock.unlink()

report = {'server':server, 'owned_remaining':owned_remaining, 'elapsed_seconds':round(time.monotonic() - started, 2), 'cases':{}}
if failure or owned_remaining:
    report['error'] = failure or 'OWNED_PROCESSES_REMAIN'
    report['ranks'] = [{'rank':rank, 'exit_code':process.poll()} for rank, process, _, _ in processes]
    excerpts = []
    for rank, process, _, log in processes:
        if process.poll() != 0:
            lines = log.read_text(errors='replace').splitlines()
            excerpts.append({'rank':rank, 'tail':'\n'.join(lines[-4:])[:700]})
            if len(excerpts) == 2:
                break
    report['diagnostics'] = excerpts
    (run / 'worker-result.json').write_text(json.dumps(report))
    sys.exit(json.dumps(report))
for case in config['cases']:
    samples = []
    for rank, _, _, log in processes:
        split = benchmark.split_batch_log(log, [item['case_id'] for item in config['cases']])
        case_log = run / (case['case_id'] + '-rank-' + str(rank) + '.log')
        case_log.write_text('\n'.join(split[case['case_id']]) + '\n')
        timings = benchmark.latency_samples(case_log, rank, 'inter-send', 0, 25, True, world=64)
        for iteration in range(5, 25):
            samples.append({'server':server, 'rank':rank, 'device':rank % 8, 'round':iteration - 5, 'iteration':iteration,
                            **timings[iteration], 'kernel_us':None, 'kernel_start_us':None})
    assert len(samples) == 160, 'WORKER_SAMPLE_COUNT_MISMATCH'
    report['cases'][case['case_id']] = samples
(run / 'worker-result.json').write_text(json.dumps(report))
print(json.dumps(report))
'''

APPEND_SAMPLES = r'''
import json
from pathlib import Path
import sys

root = Path('/runtime/tilexr-t4-bd222c03/runs') / sys.argv[1]
target = root / 'collected-samples.z'
offset = int(sys.argv[2])
data = bytes.fromhex(sys.argv[3])
assert len(data) <= 4096 and offset >= 0, 'INVALID_SAMPLE_CHUNK'
assert (target.stat().st_size if target.exists() else 0) == offset, 'SAMPLE_CHUNK_OFFSET_MISMATCH'
with target.open('ab') as output:
    output.write(data)
print(json.dumps({'written_bytes':offset + len(data)}))
'''

AGGREGATE = r'''
import hashlib
import json
from pathlib import Path
import sys
import zlib

root = Path('/runtime/tilexr-t4-bd222c03')
run_id = sys.argv[1]
run = root / 'runs' / run_id
compressed = (run / 'collected-samples.z').read_bytes()
assert hashlib.sha256(compressed).hexdigest() == sys.argv[2], 'COLLECTED_SAMPLES_HASH_MISMATCH'
reports = json.loads(zlib.decompress(compressed))
config = json.loads((run / 'run-config.json').read_text())
assert len(reports) == 8 and {report['server'] for report in reports} == set(range(8)), 'SERVER_COVERAGE_MISMATCH'
assert all(report['owned_remaining'] == 0 and 'error' not in report for report in reports), 'WORKER_FAILURE_OR_CLEANUP_UNCONFIRMED'
sys.path.insert(0, str(root / 'source/tests/moonep_combine_ht/perf_suite/common'))
import benchmark
results = []
for case in config['cases']:
    samples = [sample for report in reports for sample in report['cases'][case['case_id']]]
    assert len(samples) == 1280, 'GLOBAL_SAMPLE_COUNT_MISMATCH'
    rounds, summary = benchmark.statistics_by_round(samples, list(range(64)), 20)
    destination = run / case['case_id']
    destination.mkdir(exist_ok=False)
    benchmark.write_csv(destination / 'raw_rounds.csv', benchmark.RAW_FIELDS, samples)
    benchmark.write_csv(destination / 'rounds.csv', rounds[0], rounds)
    benchmark.write_json(destination / 'summary.json', summary)
    results.append({'case':case['case_id'], 'ranks':64, 'measurement_rounds':20, 'timing':'acl_us', **summary['acl_us']['max']})
report = {'revision':config['revision'], 'run_id':run_id, 'launch':'bridge_per_node', 'timing':'acl_us', 'owned_remaining':0, 'cases':results, 'results_directory':str(run)}
benchmark.write_json(run / 'report.json', report)
print(json.dumps(report))
'''


def main():
    state = Path.cwd() / 'ep64-t4'
    run_id = 't4-smoke-' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    with Gateway() as gateway:
        def invoke(host, script, arguments=(), timeout=60, environment=False):
            inner = shlex.join(['python3', '-c', script, *arguments])
            if environment:
                inner = 'source /usr/local/Ascend/ascend-toolkit/set_env.sh; export LD_LIBRARY_PATH=' + ROOT + '/install/lib:$LD_LIBRARY_PATH; exec ' + inner
                argv = ['docker', 'exec', 'deepep_test', 'bash', '-c', inner]
            else:
                argv = ['docker', 'exec', 'deepep_test', 'python3', '-c', script, *arguments]
            result = gateway.run(host, shlex.join(argv), timeout=timeout)
            if result.returncode:
                return {'host':host, 'error':result.stderr.decode('utf-8', 'replace')[-1800:]}
            return json.loads(result.stdout)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            gates = list(pool.map(lambda host:invoke(host, GATE, timeout=145), HOSTS))
        (state / (run_id + '-gate.json')).write_text(json.dumps(gates), encoding='utf-8')
        if any('error' in row for row in gates):
            sys.exit('IDLE_GATE_NOT_PASSED ' + json.dumps([row for row in gates if 'error' in row])[:2200])
        config = invoke(HOSTS[0], SETUP, (run_id,), timeout=50)
        if 'error' in config:
            sys.exit('SMOKE_SETUP_FAILED ' + config['error'])
        def worker(item):
            server, host = item
            try:
                return invoke(host, WORKER, (run_id, str(server)), timeout=285, environment=True)
            except (ValueError, OSError, subprocess.SubprocessError):
                return {'server':server, 'error':'WORKER_STATE_REQUIRES_CHECK'}
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            reports = list(pool.map(worker, enumerate(HOSTS)))
        (state / (run_id + '-workers.json')).write_text(json.dumps(reports), encoding='utf-8')
        failures = [row for row in reports if 'error' in row]
        if failures:
            sys.exit('T4_SMOKE_FAILED ' + json.dumps(failures[:2])[:2600])
        compressed = zlib.compress(json.dumps(reports, separators=(',', ':')).encode())
        for offset in range(0, len(compressed), 4096):
            chunk = compressed[offset:offset + 4096]
            receipt = invoke(HOSTS[0], APPEND_SAMPLES, (run_id, str(offset), chunk.hex()), timeout=30)
            if 'error' in receipt or receipt['written_bytes'] != offset + len(chunk):
                sys.exit('SAMPLE_COLLECTION_FAILED')
        import hashlib
        result = invoke(HOSTS[0], AGGREGATE, (run_id, hashlib.sha256(compressed).hexdigest()), timeout=40)
        if 'error' in result:
            sys.exit('RESULT_AGGREGATION_FAILED ' + result['error'])
    (state / (run_id + '-report.json')).write_text(json.dumps(result), encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
