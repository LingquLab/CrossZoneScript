"""CPU-only verification of both 64P BS256 branches (m128_v0 and dual_v5)."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import cache_tools

ROOT = Path(__file__).resolve().parent.parent
CANN = Path('/usr/local/Ascend/cann-9.3.0.P257')
PODB_DEPS = Path('/home/hzy/test-runs/pr43-m128-podb-32p-p257-20261213/deps')
COMMITS = {
    'm128_v0': '409f609c672d16b368ea97001daa91b7e8c94012',
    'dual_v5': '7e9a9c3ddecabe36d62d71e38733820bd808ba03',
}
UNION_SYNC = {'m128_v0': 0, 'dual_v5': 5}


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main():
    pod_kind = sys.argv[1] if len(sys.argv) > 1 else 'C'
    os.environ.pop('CCC_OVERRIDE_OPTIONS', None)
    actual_info = cache_tools.compiler_info(CANN)
    assert 'CCC_OVERRIDE_OPTIONS' not in actual_info['version']

    out_branches = []
    for branch, expected_commit in COMMITS.items():
        task = ROOT / branch
        snapshot = task / 'snapshot'
        ready = json.loads((task / 'jit/prepared.json').read_text())
        manifest = json.loads((snapshot / 'source-manifest.json').read_text())
        assert manifest['commit'] == expected_commit, f'{branch} commit mismatch'
        for name, digest in manifest['files'].items():
            assert sha(snapshot / name) == digest, f'{branch} file mismatch: {name}'

        native = next((snapshot / 'deep_gemm').glob('_C*.so'))
        assert sha(native) == ready['extension_sha256'], f'{branch} _C*.so mismatch'
        assert ready['compiler_info'] == actual_info, f'{branch} compiler_info mismatch'
        assert ready['world'] == 64 and ready['pod_union_sync'] == UNION_SYNC[branch] and len(ready['entries']) == 4

        for row in ready['entries']:
            cdir = task / 'jit/cache' / row['entry']
            meta = json.loads((cdir / 'meta.json').read_text())
            assert (cdir / '.committed').is_file() and sha(cdir / 'kernel.o') == row['sha256']
            assert cache_tools.cache_key((cdir / 'kernel.asc').read_text(), meta) == row['entry'].split('.', 1)[1]

        for tool in ('bisheng', 'ld.lld'):
            assert subprocess.run([str(task / 'jit/runtime-cann/bin' / tool), '--forbidden-compile'],
                                  capture_output=True).returncode == 78

        py_paths = [str(snapshot)]
        if pod_kind == 'B':
            assert PODB_DEPS.is_dir(), f'Missing Pod-B deps: {PODB_DEPS}'
            py_paths.append(str(PODB_DEPS))
        env = dict(os.environ)
        env.pop('CCC_OVERRIDE_OPTIONS', None)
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
            'print("NPU_ENV_JSON " + json.dumps({"torch": torch.__version__, "torch_npu": torch_npu.__version__, "npu_initialized": False}))'
        )
        p = subprocess.run([sys.executable, '-c', check_code], cwd=snapshot, env=env,
                           capture_output=True, text=True, timeout=45)
        assert p.returncode == 0, f'{branch} import failed: {(p.stderr or "")[-1200:]}'
        lines = [line[len('NPU_ENV_JSON '):] for line in p.stdout.splitlines() if line.startswith('NPU_ENV_JSON ')]
        assert len(lines) == 1
        out_branches.append(dict(
            branch=branch, commit=expected_commit, native_sha256=sha(native)[:12],
            cache_entries=4, pod_union_sync=UNION_SYNC[branch],
        ))

    res = dict(pass_=True, pod_kind=pod_kind, branches=out_branches, npu_initialized=False)
    (ROOT / 'runtime-verified.json').write_text(json.dumps(res, indent=2))
    print(json.dumps(res))


if __name__ == '__main__':
    main()
