"""Run the supplied AllToAll benchmark on two nodes with exact per-peer payloads."""
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
import time

BASE = Path(tempfile.gettempdir()) / 'tilexr-validation-f0e03742'
WORK = '/home/ma-user/.cache/glm52-prefill-f0e03742/benchmark-opt-96m16p-1/run-1'
RELAY_PORT = 29860
source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
assert hashlib.sha256(source).hexdigest() == '4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'
settings = {target.id: ast.literal_eval(node.value) for node in ast.parse(source).body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY')}
FILES = Path(__file__).parent
sources = {native: (FILES / name).read_text() for native, name in (('mpi_agent.py', 'prefill50_mpi_cpu_remote.py'), ('rank_probe.py', 'benchmark_opt_rank.py'), ('resource_probe.py', 'benchmark_opt_resources.py'))}
prepare_source = (FILES / 'benchmark_opt_run_prepare_remote.py').read_text()
for code in (*sources.values(), prepare_source):
    compile(code, 'staged source', 'exec')
# This benchmark does not depend on old profiler exports.
relay_tree = ast.parse(sources['mpi_agent.py'])
for node in relay_tree.body:
    if isinstance(node, ast.FunctionDef) and node.name == 'export_status':
        node.body = [ast.Return(value=ast.Dict(keys=[], values=[]))]
sources['mpi_agent.py'] = '#!/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3\n' + ast.unparse(ast.fix_missing_locations(relay_tree)) + '\n'
compile(sources['mpi_agent.py'], 'benchmark MPI relay', 'exec')
token = secrets.token_hex(32)
NODES = ((31414, 0, '4.30.108.8'), (30138, 1, '4.30.12.153'))


def ssh(port, text, label, timeout=350):
    process = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20', '-i', settings['KEY'], '-p', str(port), settings['HOST'], 'python3 -'], input=text, capture_output=True, text=True, timeout=timeout)
    (BASE / ('benchmark-opt-run-1-' + label + '-' + str(port) + '.stdout')).write_text(process.stdout)
    (BASE / ('benchmark-opt-run-1-' + label + '-' + str(port) + '.stderr')).write_text(process.stderr)
    result = {'port': port, 'exit': process.returncode}
    if process.stdout.strip():
        try:
            result['result'] = json.loads(process.stdout)
        except ValueError:
            result['stdout_json_valid'] = False
    return result


def prepare(node):
    port, rank, ip = node
    configuration = {'token': token, 'port': RELAY_PORT, 'kernel_launch_requested': True, 'ip': ip}
    text = 'task_rank=' + repr(rank) + '\ntask_configuration=' + repr(configuration) + '\ntask_sources=' + repr(sources) + '\n' + prepare_source
    return ssh(port, text, 'prepare', 50)


def execute(port, filename, arguments, label, timeout=350):
    text = 'import runpy,sys\nsys.argv=[' + repr(WORK + '/' + filename) + ',' + ','.join(repr(value) for value in arguments) + ']\nrunpy.run_path(sys.argv[0],run_name="__main__")\n'
    compile(text, 'remote execution', 'exec')
    return ssh(port, text, label, timeout)


def wait_for_resources():
    started = time.monotonic()
    history = []
    consecutive = 0
    while time.monotonic() - started < 120:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            samples = list(pool.map(lambda node: execute(node[0], 'resource_probe.py', [], 'resources', 25), NODES))
        history.append({'observed_unix': time.time(), 'nodes': samples})
        (BASE / 'benchmark-opt-run-1-resource-history.json').write_text(json.dumps(history))
        available = all(row['exit'] == 0 and row.get('result', {}).get('available') for row in samples)
        consecutive = consecutive + 1 if available else 0
        if consecutive >= 2:
            break
        remaining = 120 - (time.monotonic() - started)
        if remaining <= 0:
            break
        time.sleep(min(2 if available else 5, remaining))
    return {'ready': consecutive >= 2, 'elapsed_seconds': time.monotonic() - started, 'polls': len(history), 'consecutive_available': consecutive, 'first': history[0] if history else None, 'last': history[-1] if history else None}


def compact(result):
    client = result.get('client', {}).get('result', {})
    peer = client.get('peer', {})
    records = client.get('records', []) + peer.get('records', [])
    fields = ('rank', 'local_rank', 'size', 'test_exit', 'native_test_exit', 'correctness_validated', 'execution_result_valid', 'measured_rounds', 'validation_rounds', 'warmup_rounds', 'max_participant_us')
    return {'status': result['status'], 'variant': 'arbitrary-grain-20260916', 'kernel_launch_requested': True, 'logical_input_bytes_per_rank': 100663296, 'network_bytes_per_rank': 94371840, 'p2p_bytes_per_peer': 6291456, 'jetty_num': 13, 'receiver_rotation_wqes': 8, 'preparation': result['preparation'], 'resource_wait': result.get('resource_wait'), 'launcher_exit': client.get('launcher_exit'), 'ranks': [{key: row[key] for key in fields if key in row} for row in sorted(records, key=lambda value: value['rank'])], 'root_result': next((row for row in records if row['rank'] == 0), None), 'cleanup': {'node0': client.get('cleanup'), 'node1': peer.get('cleanup'), 'server_final': result.get('server', {}).get('result', {}).get('final_cleanup')}}


result = {'kernel_launch_requested': True, 'status': 'FAIL', 'preparation': [], 'case': 'alltoall-96m16p-g8'}
try:
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        result['preparation'] = list(pool.map(prepare, NODES))
    assert all(row['exit'] == 0 for row in result['preparation']), 'Benchmark launch preparation failed; no NPU launch'
    result['resource_wait'] = wait_for_resources()
    assert result['resource_wait']['ready'], 'Both nodes did not become available; no NPU launch'
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        server = pool.submit(execute, 30138, 'mpi_agent.py', ['server'], 'server')
        client = pool.submit(execute, 31414, 'mpi_agent.py', ['launch'], 'launch')
        result['client'] = client.result()
        result['server'] = server.result()
    records = result['client'].get('result', {}).get('records', []) + result['client'].get('result', {}).get('peer', {}).get('records', [])
    all_ranks_valid = len(records) == 16 and all(row.get('correctness_validated') and row.get('execution_result_valid') for row in records)
    result['status'] = 'PASS' if all_ranks_valid and all(result[label]['exit'] == 0 and result[label].get('result', {}).get('status') == 'PASS' for label in ('client', 'server')) else 'FAIL'
finally:
    (BASE / 'benchmark-opt-run-1.json').write_text(json.dumps(result))
assert result['status'] == 'PASS', 'AllToAll benchmark failed; inspect preserved state without repeating'
output = json.dumps(compact(result))
assert len(output.encode()) < 32000
print(output)
