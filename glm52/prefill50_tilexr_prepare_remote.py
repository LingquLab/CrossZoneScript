"""Prepare a fresh task directory without acquiring or initializing an NPU."""
import hashlib
import json
from pathlib import Path
import runpy
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
task_directories = {'tilexr-allgather-smoke-1': 29820, 'tilexr-allgather-6m-1': 29821, 'tilexr-allgather-12m-1': 29822}
work_name = task_configuration['work_name']
assert work_name.startswith('tilexr-allgather-')
assert work_name in task_directories
WORK = ROOT / work_name
receipt = json.loads((ROOT / 'prefill50-20261202-1/baseline-20261203-3/launch-receipt.json').read_text())
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
assert task_configuration['ip'] == ('4.30.108.8' if task_rank == 0 else '4.30.12.153')
assert task_rank in (0, 1)
assert task_configuration['kernel_launch_requested'] and task_configuration['port'] == task_directories[work_name]
qualified = ROOT / 'hccl-smoke-6' / ('client-result.json' if task_rank == 0 else 'server-result.json')
proof = json.loads(qualified.read_text())
assert proof['status'] == 'PASS' and proof['cleanup']['remaining_task_processes'] == 0
if task_rank == 0:
    assert next(row for row in proof['records'] if row['rank'] == 0)['correctness_validated']
assert hashlib.sha256(Path('/usr/local/Ascend/cann-9.2.2/lib64/libhccl.so').read_bytes()).hexdigest() == 'f66e4f2c314e6caef6f8ee8b179e4ae18e19e1f4ecf838dc123ee73538b19f4d'
for directory in ('mpi-cpu-probe-3', *(f'hccl-smoke-{i}' for i in range(1, 7)), *task_directories, 'hccl-prefill-fp8-6m-1', 'hccl-prefill-bf16-6m-1', 'hccl-prefill-bf16-12m-1'):
    previous = ROOT / directory / 'mpi_agent.py'
    if previous.is_file():
        helpers = runpy.run_path(str(previous))
        assert not helpers['owned_processes'](), 'Previous task processes remain; no launch'
binary = ROOT / 'tilexr-25ea3197-build-1/install-2/bin/tilexr_collective_perf'
assert hashlib.sha256(binary.read_bytes()).hexdigest() == 'b7859439485905676fee1e3101964ab77f2347d8083aa4ae14add55b2d4263fd'
kernel = ROOT / 'tilexr-25ea3197-build-1/install-2/lib64/tilexr/kernels/tilexr_allgather_urma_jetty_peers_kernel.o'
assert hashlib.sha256(kernel.read_bytes()).hexdigest() == '3f5e9b428970e781c22e24e98e2490686180d38b03b45edafb0e39bff602e1eb'
reference = json.loads((ROOT / 'hccl-prefill-fp8-6m-1' / ('client-result.json' if task_rank == 0 else 'server-result.json')).read_text())
assert reference['status'] == 'PASS' and reference['cleanup']['remaining_task_processes'] == 0
if task_rank == 0:
    record = next(row for row in reference['records'] if row['rank'] == 0)
    assert record['correctness_validated'] and record['input_bytes_per_rank'] == 6291456

if work_name != 'tilexr-allgather-smoke-1':
    small = json.loads((ROOT / 'tilexr-allgather-smoke-1' / ('client-result.json' if task_rank == 0 else 'server-result.json')).read_text())
    assert small['status'] == 'PASS' and small['cleanup']['remaining_task_processes'] == 0
    assert len(small['records']) == 8 and all(row['correctness_validated'] for row in small['records'])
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
