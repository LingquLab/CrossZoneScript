"""CPU-only verification of source, _C*.so, compiler identity, 6 JIT cache keys, and imports."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import cache_tools

ROOT = Path(__file__).resolve().parent.parent
CANN = Path('/usr/local/Ascend/cann-9.3.0.P257')
COMMIT = '409f609c672d16b368ea97001daa91b7e8c94012'
PODB_DEPS = Path('/home/hzy/test-runs/pr43-m128-podb-32p-p257-20261213/deps')


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def expected_ccc_override(compiler_version_text):
    m = re.search(r'CCC_OVERRIDE_OPTIONS:\s*(\S+)', compiler_version_text)
    return m.group(1) if m else None


def main():
    pod_kind = sys.argv[1] if len(sys.argv) > 1 else 'C'
    task = ROOT / 'm128'
    snapshot = task / 'snapshot'
    ready = json.loads((task / 'jit' / 'prepared.json').read_text())
    manifest = json.loads((snapshot / 'source-manifest.json').read_text())
    assert manifest['commit'] == COMMIT, f"Commit mismatch: {manifest['commit']}"
    for name, digest in manifest['files'].items():
        assert sha(snapshot / name) == digest, f'Source file mismatch: {name}'

    native = next((snapshot / 'deep_gemm').glob('_C*.so'))
    assert sha(native) == ready['extension_sha256'], 'Host extension SHA mismatch'

    # Match CCC_OVERRIDE_OPTIONS identically to the recorded compiler_info
    ccc_val = expected_ccc_override(ready['compiler_info']['version'])
    old_ccc = os.environ.get('CCC_OVERRIDE_OPTIONS')
    if ccc_val is None:
        os.environ.pop('CCC_OVERRIDE_OPTIONS', None)
    else:
        os.environ['CCC_OVERRIDE_OPTIONS'] = ccc_val
    try:
        actual_info = cache_tools.compiler_info(CANN)
    finally:
        if old_ccc is None:
            os.environ.pop('CCC_OVERRIDE_OPTIONS', None)
        else:
            os.environ['CCC_OVERRIDE_OPTIONS'] = old_ccc

    assert ready['compiler_info'] == actual_info, (
        f"Compiler info mismatch: expected={ready['compiler_info']['version'][:120]!r} "
        f"actual={actual_info['version'][:120]!r}"
    )

    assert len(ready['entries']) == 6 and ready['world'] == 32, (
        f"Expected 6 entries for world=32, got {len(ready['entries'])}, world={ready.get('world')}"
    )
    for row in ready['entries']:
        cache = task / 'jit' / 'cache' / row['entry']
        meta = json.loads((cache / 'meta.json').read_text())
        assert (cache / '.committed').is_file(), f'Missing .committed: {row["entry"]}'
        assert sha(cache / 'kernel.o') == row['sha256'], f'kernel.o SHA mismatch: {row["entry"]}'
        assert cache_tools.cache_key((cache / 'kernel.asc').read_text(), meta) == row['entry'].split('.', 1)[1], (
            f'Cache key mismatch: {row["entry"]}'
        )

    for tool in ('bisheng', 'ld.lld'):
        rc = subprocess.run([str(task / 'jit' / 'runtime-cann' / 'bin' / tool), '--forbidden-compile'],
                            capture_output=True).returncode
        assert rc == 78, f'Guard {tool} returned {rc}, expected 78'

    py_paths = [str(snapshot)]
    if pod_kind == 'B':
        assert PODB_DEPS.is_dir(), f'Missing Pod-B deps: {PODB_DEPS}'
        py_paths.append(str(PODB_DEPS))
    env = dict(os.environ)
    if ccc_val is None:
        env.pop('CCC_OVERRIDE_OPTIONS', None)
    else:
        env['CCC_OVERRIDE_OPTIONS'] = ccc_val
    env.update(
        PYTHONPATH=':'.join(py_paths),
        PYTHONDONTWRITEBYTECODE='1',
        DG_JIT_CACHE_DIR=str(task / 'jit'),
        LD_LIBRARY_PATH=str(CANN / 'tools/hcc/aarch64-target-linux-gnu/lib64') + ':' + env.get('LD_LIBRARY_PATH', ''),
    )
    check_code = (
        'import importlib.metadata, json, pathlib, torch, torch_npu, deep_gemm, tilelang, tvm_ffi; '
        'assert importlib.metadata.version("tilelang") == "0.1.15"; '
        'assert importlib.metadata.version("apache-tvm-ffi") == "0.1.12"; '
        'assert pathlib.Path(deep_gemm._C.__file__).resolve().parent == pathlib.Path.cwd() / "deep_gemm"; '
        'assert not torch.npu.is_initialized(); '
        'print("NPU_ENV_JSON " + json.dumps({'
        '"torch_version": torch.__version__, '
        '"torch_npu_version": torch_npu.__version__, '
        '"npu_initialized": torch.npu.is_initialized(), '
        '"tilelang_version": importlib.metadata.version("tilelang"), '
        '"tvm_ffi_version": importlib.metadata.version("apache-tvm-ffi"), '
        '"ccc_override": ' + repr(ccc_val) +
        '}))'
    )
    p = subprocess.run([sys.executable, '-c', check_code], cwd=snapshot, env=env,
                       capture_output=True, text=True, timeout=40)
    assert p.returncode == 0, 'Host import failed: ' + (p.stderr or '')[-1500:]
    lines = [line[len('NPU_ENV_JSON '):] for line in p.stdout.splitlines() if line.startswith('NPU_ENV_JSON ')]
    assert len(lines) == 1, 'Missing structured Host import output'
    environment = json.loads(lines[0])
    assert environment['npu_initialized'] is False

    result = {
        'pass_': True,
        'pod_kind': pod_kind,
        'commit': manifest['commit'],
        'native_sha256': sha(native),
        'cache_entries': len(ready['entries']),
        'world': ready['world'],
        'ccc_override': ccc_val,
        'environment': environment,
        'runtime_compile_guard_verified': True,
        'host_import_without_npu': True,
        'npu_initialized': False,
    }
    (ROOT / 'runtime-verified.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
