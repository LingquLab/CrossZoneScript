"""Prepare a fresh task directory without acquiring or initializing an NPU."""
import hashlib
import json
from pathlib import Path
import runpy
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
task_directories = {'hccl-smoke-6': 29800, 'hccl-prefill-fp8-6m-1': 29810, 'hccl-prefill-bf16-6m-1': 29811, 'hccl-prefill-bf16-12m-1': 29812}
work_name = task_configuration.get('work_name', 'hccl-smoke-6')
assert work_name in task_directories
WORK = ROOT / work_name
receipt = json.loads((ROOT / 'prefill50-20261202-1/baseline-20261203-3/launch-receipt.json').read_text())
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
assert task_configuration['ip'] == ('4.30.108.8' if task_rank == 0 else '4.30.12.153')
assert task_rank in (0, 1)
assert task_configuration['kernel_launch_requested'] and task_configuration['port'] == task_directories[work_name]
if work_name != 'hccl-smoke-6':
    qualified = ROOT / 'hccl-smoke-6' / ('client-result.json' if task_rank == 0 else 'server-result.json')
    proof = json.loads(qualified.read_text())
    assert proof['status'] == 'PASS' and proof['cleanup']['remaining_task_processes'] == 0
    if task_rank == 0:
        assert next(row for row in proof['records'] if row['rank'] == 0)['correctness_validated']
    assert hashlib.sha256(Path('/usr/local/Ascend/cann-9.2.2/lib64/libhccl.so').read_bytes()).hexdigest() == 'f66e4f2c314e6caef6f8ee8b179e4ae18e19e1f4ecf838dc123ee73538b19f4d'
for directory in ('mpi-cpu-probe-3', *(f'hccl-smoke-{i}' for i in range(1, 7)), *task_directories):
    previous = ROOT / directory / 'mpi_agent.py'
    if previous.is_file():
        helpers = runpy.run_path(str(previous))
        assert not helpers['owned_processes'](), 'Previous task processes remain; no launch'
binary = ROOT / 'hccltest-build-1/src/bin/all_gather_test'
assert hashlib.sha256(binary.read_bytes()).hexdigest() == 'e76c5ed9dfe459be781b7b257e1ac4457e44a4b20f8b9b31fcdffa7a501932ee'
assert set(task_sources) == {'mpi_agent.py', 'rank_probe.py', 'resource_probe.py'}
for name, code in task_sources.items():
    compile(code, name, 'exec')
WORK.mkdir(exist_ok=False, mode=0o700)
for name, code in task_sources.items():
    path = WORK / name
    path.write_text(code)
    path.chmod(0o700)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == hashlib.sha256(code.encode()).hexdigest()
(WORK / 'config.json').write_text(json.dumps(task_configuration))
(WORK / 'config.json').chmod(0o600)
helpers = runpy.run_path(str(WORK / 'resource_probe.py'))
devices = helpers['probe_devices'](task_rank)
(WORK / 'preparation-resources.json').write_text(json.dumps({'observed_unix': time.time(), 'devices': devices}))
print(json.dumps({'status': 'PREPARED_NO_NPU_INITIALIZATION', 'kernel_launch': False, 'rank': task_rank, 'devices': devices, 'runtime_sha256': hashlib.sha256((WORK / 'mpi_agent.py').read_bytes()).hexdigest()}))
