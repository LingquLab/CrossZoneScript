"""Stage bounded MPI launch helpers after CPU parsing succeeds; no NPU initialization."""
import hashlib
import json
import os
import subprocess
from pathlib import Path
import runpy
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
BENCH = ROOT / 'benchmark-opt-96m16p-1'
CASE = BENCH / 'case-96m16p-g8-1'
WORK = BENCH / 'run-2'
BOOTS = ('7b9445c32529261d46148d14375074c40d608ce042e849d100c1e334d639f28e', 'd3f1f0200e979062374a2840f4c86d9dae2e30e7e7cd60f70dc59935844cef00')
assert task_rank in (0, 1)
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == BOOTS[task_rank]
assert task_configuration['ip'] == ('4.30.108.8' if task_rank == 0 else '4.30.12.153')
assert task_configuration['port'] == 29861 and task_configuration['kernel_launch_requested'] is True
previous = BENCH / 'run-1/mpi_agent.py'
assert previous.is_file() and not runpy.run_path(str(previous))['owned_processes'](), 'Previous test processes remain; no repeat'

assert json.loads((BENCH / 'build-arbitrary-1.json').read_text())['status'] == 'PASS'
proof = json.loads((CASE / 'prepare.json').read_text())
assert proof['status'] == 'PASS' and proof['kernel_launch'] is False
assert [row['rank'] for row in proof['rank_configs']] == list(range(task_rank * 8, task_rank * 8 + 8))
binary = BENCH / 'build-arbitrary-1/aiv_urma_tilexr'
assert hashlib.sha256(binary.read_bytes()).hexdigest() == '5215eec6ed3db5b8a98f4abc206cac65648c161f0271733f8626aeb039a70ea4'
assert hashlib.sha256((CASE / 'hccl_rootinfo.json').read_bytes()).hexdigest() == proof['rootinfo_snapshot_sha256']
probe_env = {key: value for key, value in os.environ.items() if not key.startswith('TILEXR_')}
probe_env.update(TILEXR_WARMUP_ITERATIONS='5', TILEXR_MEASURED_ITERATIONS='50', TILEXR_COMM_DOMAIN='61')
for row in proof['rank_configs']:
    config_path = CASE / ('rank-' + str(row['rank']) + '.json')
    assert hashlib.sha256(config_path.read_bytes()).hexdigest() == row['configuration_sha256']
    parsed = subprocess.run([str(CASE / 'config_probe'), str(config_path)], env=probe_env, capture_output=True, timeout=10)
    assert parsed.returncode == 0 and not parsed.stdout.strip() and not parsed.stderr.strip(), 'CPU parser rejected requested iteration parameters'

assert set(task_sources) == {'mpi_agent.py', 'rank_probe.py', 'resource_probe.py'}
for name, code in task_sources.items():
    compile(code, name, 'exec')
WORK.mkdir(mode=0o700, exist_ok=False)
for name, code in task_sources.items():
    path = WORK / name
    path.write_text(code)
    path.chmod(0o700)
configuration = dict(task_configuration)
configuration['case_hashes'] = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in [CASE / 'op.json', CASE / 'hccl_rootinfo.json', *(CASE / ('rank-' + str(rank) + '.json') for rank in range(task_rank * 8, task_rank * 8 + 8))]}
(WORK / 'config.json').write_text(json.dumps(configuration))
(WORK / 'config.json').chmod(0o600)
resources = runpy.run_path(str(WORK / 'resource_probe.py'))['probe_devices'](task_rank)
result = {'status': 'PREPARED_NO_NPU_INITIALIZATION', 'kernel_launch': False, 'node': task_rank, 'devices': resources, 'observed_unix': time.time(), 'helper_hashes': {name: hashlib.sha256(code.encode()).hexdigest() for name, code in task_sources.items()}}
(WORK / 'preparation.json').write_text(json.dumps(result))
print(json.dumps(result))
