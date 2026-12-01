# Copyright (c) 2026 TileXR Project.
# Build the exact vLLM source for the empty backend; do not install the engine or run NPU APIs.
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import zipfile
ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
ENV = ROOT / 'env'
SOURCE = ROOT / 'sources/vllm-ced6857afa0ea7b2e3f0846a62e1394e90f15607'
prepared = ROOT / 'engine-prepare-2.json'
if not prepared.is_file():
    prepared = ROOT / 'engine-prepare-1.json'
assert json.loads(prepared.read_text())['status'] == 'LOCAL_ENGINE_PREREQUISITES_PREPARED'
receipt = ROOT / 'vllm-empty-build-1-receipt.json'
assert not receipt.exists(), 'inspect previous empty backend build before replay'
receipt.write_text(json.dumps({'pid': os.getpid(), 'started_unix': time.time()}))
report = {'status': 'FAIL', 'phase': 'verify-cpu-torch-import', 'kernel_launch_requested': False, 'npu_runtime_import_requested': False, 'engine_installed': False, 'source_commit': 'ced6857afa0ea7b2e3f0846a62e1394e90f15607'}
state = ROOT / 'vllm-empty-build-1.json'
environment = {k:v for k,v in os.environ.items() if not k.startswith('PIP_')}
environment.update({'VLLM_TARGET_DEVICE': 'empty', 'VLLM_VERSION_OVERRIDE': '0.30.0+empty', 'VLLM_REQUIRE_RUST_FRONTEND': '0', 'TORCH_DEVICE_BACKEND_AUTOLOAD': '0', 'MAX_JOBS': '2', 'CARGO_BUILD_JOBS': '2', 'CARGO_NET_OFFLINE': 'true', 'PIP_CONFIG_FILE': os.devnull, 'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'PIP_CACHE_DIR': str(ROOT / 'pip-cache')})
try:
    state.write_text(json.dumps(report))
    probe = "import torch,json;print(json.dumps({'version':torch.__version__,'path':torch.__file__,'cuda_build':torch.version.cuda}))"
    process = subprocess.run([str(ENV / 'bin/python'), '-I', '-B', '-c', probe], env=environment, capture_output=True, text=True, timeout=60)
    (ROOT / 'torch-cpu-import-1.stderr').write_text(process.stderr)
    report['torch_cpu_import_exit_code'] = process.returncode
    assert process.returncode == 0, 'CPU Torch import failed'
    report['torch_cpu_import'] = json.loads(process.stdout)
    assert report['torch_cpu_import']['version'].split('+')[0] == '2.10.0' and report['torch_cpu_import']['cuda_build'] is None
    assert report['torch_cpu_import']['path'].startswith(str(ENV) + '/')
    report['phase'] = 'build-vllm-empty-wheel'
    state.write_text(json.dumps(report))
    output = ROOT / 'built-packages/vllm-empty-1'
    output.mkdir(parents=True)
    command = [str(ENV / 'bin/python'), '-I', '-B', '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '--wheel-dir', str(output), str(SOURCE)]
    with (ROOT / 'vllm-empty-build-1.log').open('wb') as handle:
        process = subprocess.run(command, env=environment, stdout=handle, stderr=subprocess.STDOUT, timeout=900)
    report['wheel_build_exit_code'] = process.returncode
    assert process.returncode == 0, 'empty vLLM wheel build failed'
    candidates = list(output.glob('vllm-0.30.0+empty-*.whl'))
    assert len(candidates) == 1
    wheel = candidates[0]
    digest = hashlib.sha256()
    with wheel.open('rb') as handle:
        for block in iter(lambda:handle.read(8388608), b''):
            digest.update(block)
    report['wheel'] = {'path': str(wheel), 'bytes': wheel.stat().st_size, 'sha256': digest.hexdigest()}
    with zipfile.ZipFile(wheel) as package:
        names = package.namelist()
        assert not any(name.startswith('vllm/_C.') and name.endswith('.so') for name in names), 'unexpected custom CUDA extension in empty build'
        metadata = package.read(next(name for name in names if name.endswith('.dist-info/METADATA'))).decode()
        assert 'Version: 0.30.0+empty\n' in metadata
        report['vllm_fastapi_requirement'] = next(line for line in metadata.splitlines() if line.startswith('Requires-Dist: fastapi'))
        report['vllm_opencv_requirement'] = next(line for line in metadata.splitlines() if line.startswith('Requires-Dist: opencv-python-headless'))
        report['optional_rust_artifacts'] = [name for name in names if name.startswith('vllm/_rust_') and name.endswith('.so')]
    plugin = ROOT / 'packages/vllm_ascend-0.30.0-cp311-cp311-manylinux_2_34_aarch64.whl'
    with zipfile.ZipFile(plugin) as package:
        metadata = package.read(next(name for name in package.namelist() if name.endswith('.dist-info/METADATA'))).decode()
        report['plugin_fastapi_requirement'] = next(line for line in metadata.splitlines() if line.startswith('Requires-Dist: fastapi'))
    report['dependency_status'] = 'FASTAPI_CONSTRAINT_CONFLICT_REMAINS; engine not installed'
    report['phase'] = 'finished'
    report['status'] = 'EMPTY_VLLM_WHEEL_BUILT'
except Exception as error:
    report['error_class'] = type(error).__name__
    if isinstance(error, subprocess.TimeoutExpired):
        report['timeout_seconds'] = error.timeout
state.write_text(json.dumps(report))
print(json.dumps(report))
raise SystemExit(0 if report['status'] == 'EMPTY_VLLM_WHEEL_BUILT' else 1)
