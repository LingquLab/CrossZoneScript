"""只读核对 dispatch/combine 对照所需的现有后端与 profiler，不运行 NPU。"""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
ARC = Path('/home/c00996840/ai/ArcVexa')
SOURCE = ARC / 'third_party/DeepEP-Ascend'
TARGET = Path('/home/anaconda3/envs/arc-vexa/lib/arcvexa/backends/deepep-ascend')
CANN = Path('/home/Ascend/cann-9.2.0')
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'


def main():
    source_exists = (SOURCE / '.git').exists()
    backend = dict(source_exists=source_exists, isolated_install_exists=(TARGET / 'deep_ep').is_dir())
    if source_exists:
        backend['revision'] = subprocess.check_output(['git', '-C', str(SOURCE), 'rev-parse', 'HEAD'], timeout=15).decode().strip()
        backend['source_clean'] = not subprocess.check_output(['git', '-C', str(SOURCE), 'status', '--porcelain'], timeout=15).strip()
        header = SOURCE / 'csrc/kernels/comm/hcomm.hpp'
        backend['hcomm_header_sha256'] = hashlib.sha256(header.read_bytes()).hexdigest()
        backend['ubmem_listen_port_call_present'] = 'local.scaleup_mem = {mem_desc, get_listen_port(scaleup_mem_endpoint)}' in header.read_text()
        backend['root_agents_present'] = bool(subprocess.check_output(['git', '-C', str(SOURCE), 'ls-tree', '--name-only', 'HEAD', 'AGENTS.md'], timeout=15).strip())
    backend['native_artifacts'] = [dict(name=p.name, bytes=p.stat().st_size,
        sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in (TARGET / 'deep_ep').glob('_C.*.so')]
    code = ('import importlib.util,json; names=["deep_ep","torch","torch_npu","numpy"]; '
            'print(json.dumps({n:(str(importlib.util.find_spec(n).origin) if importlib.util.find_spec(n) else None) for n in names}))')
    p = subprocess.run([PYTHON, '-I', '-B', '-c', code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    assert p.returncode == 0, 'python_metadata_probe_failed'
    clock = json.loads((ROOT / '.exp-validation/clock-focused-cxx17/manifest.json').read_text())
    assert clock['status'] == 'passed' and clock['single_device_jit_compile_load_passed']
    build = json.loads((ARC / 'run/scripts/ep64-deepep-build-result.json').read_text())
    result = dict(status='passed', inspection_complete=True, read_only=True, npu_tests_run=False,
        clock_binary_sha256=clock['binary_sha256'], backend=backend, default_python_modules=json.loads(p.stdout),
        prior_backend_build={k: build[k] for k in ('status','backend_revision','hcomm_compat_declaration','wheel_sha256') if k in build},
        profiler_paths={str(path):path.exists() for path in (CANN/'lib64/libmsprofiler.so', CANN/'tools/profiler/bin/msprof')},
        arcvexa_tests_restarted=False)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
