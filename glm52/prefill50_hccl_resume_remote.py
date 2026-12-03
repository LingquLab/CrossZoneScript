"""Verify a prepared FP8 benchmark never launched before permitting a scoped continuation."""
import hashlib
import json
from pathlib import Path
import runpy
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
WORK = ROOT / 'hccl-prefill-fp8-6m-1'
receipt = json.loads((ROOT / 'prefill50-20261202-1/baseline-20261203-3/launch-receipt.json').read_text())
assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
configuration = json.loads((WORK / 'config.json').read_text())
assert configuration['payload'] == {'datatype': 'fp8e4m3', 'input_bytes': 6291456}
assert configuration['port'] == 29810 and configuration['work_name'] == WORK.name
assert hashlib.sha256((WORK / 'mpi_agent.py').read_bytes()).hexdigest() == '36057c0d89d2c4048cbb836c5b200baa2c772afedb7ea5fb7231651797351ba0'
assert hashlib.sha256((WORK / 'rank_probe.py').read_bytes()).hexdigest() == expected_rank_sha256
assert hashlib.sha256((WORK / 'resource_probe.py').read_bytes()).hexdigest() == expected_resources_sha256
assert hashlib.sha256(Path('/usr/local/Ascend/cann-9.2.2/lib64/libhccl.so').read_bytes()).hexdigest() == 'f66e4f2c314e6caef6f8ee8b179e4ae18e19e1f4ecf838dc123ee73538b19f4d'
assert hashlib.sha256((ROOT / 'hccltest-build-1/src/bin/all_gather_test').read_bytes()).hexdigest() == 'e76c5ed9dfe459be781b7b257e1ac4457e44a4b20f8b9b31fcdffa7a501932ee'
assert not any((WORK / name).exists() for name in ('client-result.json', 'server-result.json', 'server-ready.json', 'launcher.stdout'))
assert not list(WORK.glob('rank-*.json'))
helpers = runpy.run_path(str(WORK / 'mpi_agent.py'))
assert not helpers['owned_processes'](), 'Prepared workload has task-owned processes; no continuation'
print(json.dumps({'read_only': True, 'kernel_launch': False, 'prepared_work_verified': True, 'prior_launch_artifacts': False, 'remaining_task_processes': 0, 'observed_unix': time.time()}))
