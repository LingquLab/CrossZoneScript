"""CPU-only verification of 16P M128 (409f609) BS32 E96 topk6 V0 prepared artifacts."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import cache_tools

ROOT = Path(__file__).resolve().parent.parent
CANN = Path('/usr/local/Ascend/cann-9.3.0.P257')
COMMIT = '409f609c672d16b368ea97001daa91b7e8c94012'


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main():
    os.environ.pop('CCC_OVERRIDE_OPTIONS', None)
    actual_info = cache_tools.compiler_info(CANN)
    assert 'CCC_OVERRIDE_OPTIONS' not in actual_info['version']

    task = ROOT / 'm128_v0'
    snapshot = task / 'snapshot'
    ready = json.loads((task / 'jit/prepared.json').read_text())
    manifest = json.loads((snapshot / 'source-manifest.json').read_text())
    assert manifest['commit'] == COMMIT
    for name, digest in manifest['files'].items():
        assert sha(snapshot / name) == digest, f'file mismatch: {name}'

    native = next((snapshot / 'deep_gemm').glob('_C*.so'))
    assert sha(native) == ready['extension_sha256']
    assert ready['compiler_info'] == actual_info
    assert ready['world'] == 16 and ready['num_experts'] == 96 and ready['batch_sizes'] == [32]
    assert ready['topk'] == 6 and ready['interleave_nz'] is True and len(ready['entries']) == 5
    assert any(e.get('timer') is True and e.get('combine_urma') is True for e in ready['entries'])

    for row in ready['entries']:
        cdir = task / 'jit/cache' / row['entry']
        meta = json.loads((cdir / 'meta.json').read_text())
        assert (cdir / '.committed').is_file() and sha(cdir / 'kernel.o') == row['sha256']
        assert cache_tools.cache_key((cdir / 'kernel.asc').read_text(), meta) == row['entry'].split('.', 1)[1]

    for tool in ('bisheng', 'ld.lld'):
        assert subprocess.run([str(task / 'jit/runtime-cann/bin' / tool), '--forbidden-compile'],
                              capture_output=True).returncode == 78

    env = dict(os.environ)
    env.pop('CCC_OVERRIDE_OPTIONS', None)
    env.update(
        PYTHONPATH=str(snapshot),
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
        'print("NPU_ENV_JSON " + json.dumps({"torch": torch.__version__, "torch_npu": torch_npu.__version__, "npu_initialized": False}))'
    )
    p = subprocess.run([sys.executable, '-c', check_code], cwd=snapshot, env=env,
                       capture_output=True, text=True, timeout=45)
    assert p.returncode == 0, f'import failed: {(p.stderr or "")[-1200:]}'
    assert any(line.startswith('NPU_ENV_JSON ') for line in p.stdout.splitlines())

    res = dict(pass_=True, world=16, num_experts=96, bs=32, topk=6, cache_entries=5, npu_initialized=False)
    (ROOT / 'runtime-verified.json').write_text(json.dumps(res, indent=2))
    print(json.dumps(res))


if __name__ == '__main__':
    main()
