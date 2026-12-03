"""Benchmark one prefill-sized AICPU TS AllGather after reusing retained qualification."""
import argparse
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
parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
arguments = json.loads(Path(parser.parse_args().args_file).read_text())
assert set(arguments) == {'case'}
CASES = {'fp8_6m': ('hccl-prefill-fp8-6m-1', 29810, 'fp8e4m3', 6291456), 'bf16_6m': ('hccl-prefill-bf16-6m-1', 29811, 'bfp16', 6291456), 'bf16_12m': ('hccl-prefill-bf16-12m-1', 29812, 'bfp16', 12582912)}
CASE_NAME = arguments['case']
assert CASE_NAME in CASES
WORK_NAME, RELAY_PORT, DATATYPE, INPUT_BYTES = CASES[CASE_NAME]
WORK = '/home/ma-user/.cache/glm52-prefill-f0e03742/' + WORK_NAME
source = (BASE / 'profile50_0b522264_controller_v1.py').read_bytes()
assert hashlib.sha256(source).hexdigest() == '4e809213fb72fabfb1b5efc0e911131f628f402592282a5689e6b8bff3fe3ddf'
settings = {target.id: ast.literal_eval(node.value) for node in ast.parse(source).body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name) and target.id in ('HOST', 'KEY')}
FILES = Path(__file__).parent
sources = {native: (FILES / name).read_text() for native, name in (('mpi_agent.py', 'prefill50_mpi_cpu_remote.py'), ('rank_probe.py', 'prefill50_hccl_payload_rank.py'), ('resource_probe.py', 'prefill50_resources.py'))}
prepare_source = (FILES / 'prefill50_hccl_prepare_remote.py').read_text()
for code in (*sources.values(), prepare_source):
    compile(code, 'staged source', 'exec')
token = secrets.token_hex(32)
NODES = ((31414, 0, '4.30.108.8'), (30138, 1, '4.30.12.153'))


def ssh(port, text, label, timeout=350):
    process = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=20', '-i', settings['KEY'], '-p', str(port), settings['HOST'], 'python3 -'], input=text, capture_output=True, text=True, timeout=timeout)
    (BASE / (('prefill50-hccl-payload-' + CASE_NAME + '-resume1-') + label + '-' + str(port) + '.stdout')).write_text(process.stdout)
    (BASE / (('prefill50-hccl-payload-' + CASE_NAME + '-resume1-') + label + '-' + str(port) + '.stderr')).write_text(process.stderr)
    result = {'port': port, 'exit': process.returncode}
    if process.stdout.strip():
        try:
            result['result'] = json.loads(process.stdout)
        except ValueError:
            result['stdout_json_valid'] = False
    return result


def prepare(node):
    port, rank, ip = node
    configuration = {'token': token, 'port': RELAY_PORT, 'kernel_launch_requested': True, 'ip': ip, 'work_name': WORK_NAME, 'payload': {'datatype': DATATYPE, 'input_bytes': INPUT_BYTES}}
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
    while time.monotonic() - started < 240:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            samples = list(pool.map(lambda node: execute(node[0], 'resource_probe.py', [], 'resources', 25), NODES))
        history.append({'observed_unix': time.time(), 'nodes': samples})
        (BASE / ('prefill50-hccl-payload-' + CASE_NAME + '-resource-history.json')).write_text(json.dumps(history))
        available = all(row['exit'] == 0 and row.get('result', {}).get('available') for row in samples)
        consecutive = consecutive + 1 if available else 0
        if consecutive >= 2:
            break
        remaining = 240 - (time.monotonic() - started)
        if remaining <= 0:
            break
        time.sleep(min(2 if available else 5, remaining))
    return {'ready': consecutive >= 2, 'elapsed_seconds': time.monotonic() - started, 'polls': len(history), 'consecutive_available': consecutive, 'first': history[0] if history else None, 'last': history[-1] if history else None}


def compact(result):
    client = result.get('client', {}).get('result', {})
    peer = client.get('peer', {})
    records = client.get('records', []) + peer.get('records', [])
    fields = ('rank', 'local_rank', 'size', 'test_exit', 'native_test_exit', 'accelerator', 'timing_scope', 'input_bytes_per_rank', 'correctness_validated', 'execution_result_valid')
    return {'case': CASE_NAME, 'datatype': DATATYPE, 'input_bytes_per_rank': INPUT_BYTES, 'qualification_reused': 'hccl-smoke-6', 'status': result['status'], 'kernel_launch_requested': True, 'preparation': result['preparation'], 'resource_wait': result.get('resource_wait'), 'launcher_exit': client.get('launcher_exit'), 'ranks': [{key: row[key] for key in fields if key in row} for row in sorted(records, key=lambda value: value['rank'])], 'root_result': next((row for row in records if row['rank'] == 0), None), 'cleanup': {'node0': client.get('cleanup'), 'node1': peer.get('cleanup'), 'server_final': result.get('server', {}).get('result', {}).get('final_cleanup')}}


assert CASE_NAME == 'fp8_6m'
proof_path = BASE / 'glm52-prefill50-hccl-payload-fp8_6m.json'
prior = json.loads(proof_path.read_text())
assert prior['status'] == 'FAIL' and not prior['resource_wait']['ready']
assert 'client' not in prior and 'server' not in prior
assert len(prior['preparation']) == 2 and all(row['exit'] == 0 for row in prior['preparation'])
archive = BASE / 'glm52-prefill50-hccl-payload-fp8_6m-preflight-failure-1.json'
with archive.open('x') as saved:
    saved.write(json.dumps(prior))
remote = (FILES / 'prefill50_hccl_resume_remote.py').read_text()
rank_hash = hashlib.sha256((FILES / 'prefill50_hccl_payload_rank.py').read_bytes()).hexdigest()
resource_hash = hashlib.sha256((FILES / 'prefill50_resources.py').read_bytes()).hexdigest()
def inspect(node):
    return ssh(node[0], 'expected_rank_sha256=' + repr(rank_hash) + '\nexpected_resources_sha256=' + repr(resource_hash) + '\n' + remote, 'resume-check', 40)
result = {'kernel_launch_requested': True, 'status': 'FAIL', 'preparation': prior['preparation'], 'case': CASE_NAME, 'qualification_reused': 'hccl-smoke-6', 'prior_result_preserved': True}
try:
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        result['continuation_checks'] = list(pool.map(inspect, NODES))
    assert all(row['exit'] == 0 and row.get('result', {}).get('prepared_work_verified') for row in result['continuation_checks']), 'Continuation prerequisite failed; no launch'
    result['resource_wait'] = wait_for_resources()
    assert result['resource_wait']['ready'], 'Resources unavailable; prepared workload remains unlaunched'
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        server = pool.submit(execute, 30138, 'mpi_agent.py', ['server'], 'server')
        client = pool.submit(execute, 31414, 'mpi_agent.py', ['launch'], 'launch')
        result['client'] = client.result()
        result['server'] = server.result()
    result['status'] = 'PASS' if all(result[label]['exit'] == 0 and result[label].get('result', {}).get('status') == 'PASS' for label in ('client', 'server')) else 'FAIL'
finally:
    proof_path.write_text(json.dumps(result))
    (BASE / 'glm52-prefill50-hccl-payload-fp8_6m-resume1.json').write_text(json.dumps(result))
assert result['status'] == 'PASS', 'Payload continuation failed; inspect saved state without repeating'
summary = compact(result)
summary.update(continuation_checks=result['continuation_checks'], prior_result_preserved=True)
output=json.dumps(summary)
assert len(output.encode())<32000
print(output)
