"""Verify the shared pinned runtime and probe task-owned TCP endpoints without using NPUs."""
import hashlib
import json
import pathlib
import re
import secrets
import shlex
import socket
import subprocess
import sys
import time

alias, launch_id = sys.argv[1:]
assert alias in ('ma-0', 'ma-1', 'ma-2')
assert re.fullmatch(r'pair-[0-9a-f]{16}', launch_id)
commit = '24db130f6d8e22595d6a71eb0455e1943e793be0'
base = pathlib.Path.home() / 'work/tilexr_moonep_validation'
runtime_root = base / 'ma-2' / commit
source = runtime_root / 'TileXR'
prefix = runtime_root / 'install'
directory = base / 'ma-0' / commit / launch_id
directory.mkdir(parents=True, exist_ok=True)
directory.chmod(0o700)
assert json.loads((runtime_root / 'source.json').read_text())['commit'] == commit
build = json.loads((runtime_root / 'build-result.json').read_text())
assert build['status'] == 'PASS'
artifacts = [item for item in build['artifacts'] if pathlib.Path(item['path']).name in (
    'libtile-comm.so', 'libtilexr-moonep.so', 'libtilexr-moonep-dispatch.so',
    'tilexr_moonep_dispatch_urma_kernel.o', 'tilexr_moonep_planner_kernel.o')]
assert len(artifacts) == 5
for item in artifacts:
    assert hashlib.sha256(pathlib.Path(item['path']).read_bytes()).hexdigest() == item['sha256']
config_dir = base / alias / commit / 'rootinfo-config-v1'
config_result = json.loads((config_dir / 'result.json').read_text())
config = config_dir / 'rootinfo-eid-only.json'
assert config_result['status'] == 'PASS' and config_result['alias'] == alias
assert hashlib.sha256(config.read_bytes()).hexdigest() == config_result['config_sha256']
assert hashlib.sha256(pathlib.Path('/etc/hccl_rootinfo.json').read_bytes()).hexdigest() == config_result['original_sha256']

case_id = 'dispatch-16rank-2node-4k-ep16-grouped-urma'
cases = directory / 'cases.json'
case_payload = {'cases': [{'case_id': case_id, 'S': 4096, 'K': 8, 'E': 32,
    'H': 7168, 'Hf': 2048, 'B': 4, 'P': 1, 'dtype': 'bfloat16',
    'routing_pattern': 'balanced', 'route_distribution': 'rank_shifted_uniform',
    'seed': 1234, 'warmup': 1, 'iterations': 1, 'correctness': True}]}
if alias == 'ma-0':
    assert not cases.exists(), 'Task already prepared; inspect saved evidence instead of replaying'
    cases.write_text(json.dumps(case_payload, indent=2))

shell = 'set -e\nsource ' + shlex.quote(str(source / 'scripts/common_env.sh')) + '\n'
shell += 'export LD_LIBRARY_PATH=' + shlex.quote(str(prefix / 'lib64')) + ':${LD_LIBRARY_PATH:-}\n'
shell += 'cd ' + shlex.quote(str(source)) + '\n'
shell += shlex.join([sys.executable, '-m', 'tools.moonep.distributed_node', '--help']) + '\n'
shell += shlex.join(['ldd', str(prefix / 'lib64/libtile-comm.so')]) + '\n'
with (directory / (alias + '-cpu-preflight.log')).open('wb') as log:
    check = subprocess.run(['bash', '-c', shell], stdout=log, stderr=subprocess.STDOUT, timeout=40)
assert check.returncode == 0, 'Runtime CPU preflight failed; log retained'
assert 'not found' not in (directory / (alias + '-cpu-preflight.log')).read_text()

settings_file = directory / 'settings.private.json'
endpoint = '4.30.87.23'
ports = []
listeners = []
if alias == 'ma-0':
    try:
        for _ in range(20):
            first = socket.socket()
            first.bind((endpoint, 0))
            port = first.getsockname()[1]
            second = socket.socket()
            try:
                assert port < 65534
                second.bind((endpoint, port + 1))
            except (OSError, AssertionError):
                first.close()
                second.close()
                continue
            listeners = [first, second]
            break
        assert len(listeners) == 2, 'No consecutive free native rendezvous ports'
        third = socket.socket()
        third.bind((endpoint, 0))
        listeners.append(third)
        ports = [listener.getsockname()[1] for listener in listeners]
        for listener in listeners:
            listener.listen(1)
            listener.settimeout(40)
        settings = {'launch_id': launch_id, 'launch_secret': secrets.token_hex(32),
                    'comm_id': f'{endpoint}:{ports[0]}', 'barrier_addr': f'{endpoint}:{ports[2]}',
                    'probe_ports': ports, 'source_commit': commit}
        with settings_file.open('x', encoding='utf-8') as stream:
            stream.write(json.dumps(settings))
        settings_file.chmod(0o600)
        for listener in listeners:
            with listener.accept()[0] as client:
                client.settimeout(5)
                expected = launch_id.encode()
                received = bytearray()
                while len(received) < len(expected):
                    chunk = client.recv(len(expected) - len(received))
                    assert chunk, 'TCP probe client closed before sending its task token'
                    received.extend(chunk)
                assert received == expected
                client.sendall(b'ok')
    finally:
        for listener in listeners:
            listener.close()
else:
    deadline = time.monotonic() + 45
    while not settings_file.exists():
        assert time.monotonic() < deadline, 'Shared task settings were not published'
        time.sleep(0.2)
    settings = json.loads(settings_file.read_text())
    assert settings['launch_id'] == launch_id and settings['source_commit'] == commit
    ports = settings['probe_ports']
    for port in ports:
        with socket.create_connection((endpoint, port), timeout=8) as connection:
            connection.settimeout(5)
            connection.sendall(launch_id.encode())
            assert connection.recv(8) == b'ok'
assert json.loads(cases.read_text()) == case_payload
sys.path.insert(0, str(source))
from tools.moonep.config import load_cases
from tools.moonep.planner_reference import deterministic_rank_topk
parsed_case, = load_cases(cases)
cross_node_sources = 0
for rank in range(16):
    experts = deterministic_rank_topk(rank, 16, parsed_case.tokens_per_rank,
        parsed_case.topk, parsed_case.expert_count, parsed_case.route_distribution)
    peers = {expert // 2 for expert in experts}
    assert len(peers) == 16 and any(peer // 8 != rank // 8 for peer in peers)
    cross_node_sources += 1
result = {'status': 'PASS', 'alias': alias, 'launch_id': launch_id, 'run_directory': str(directory),
          'source_commit': commit, 'runtime_artifacts_verified': len(artifacts),
          'config_sha256': config_result['config_sha256'], 'cpu_preflight': 'PASS',
          'tcp_probe': {'server': endpoint, 'ports': ports, 'connected': True},
          'case': case_payload['cases'][0], 'cross_node_routing_sources': cross_node_sources,
          'device_work_launched': False}
(directory / (alias + '-prepared.json')).write_text(json.dumps(result, indent=2))
print(json.dumps(result))
