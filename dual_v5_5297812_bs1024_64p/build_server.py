"""Offline CPU-only builder on Jump-53/megamoe_hzy_p257 for 64P BS1024 dual-group-m128-v5 (5297812)."""
import copy
import ctypes
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

import cache_tools

ROOT = Path('/dev/shm/dual-v5-5297812-64p-bs1024-20261218')
REUSE_CLOCK_CACHE = Path('/dev/shm/dual-v5-8e8cdae-64p-bs256-20261217/dual_v5/jit/cache')
CANN = Path('/usr/local/Ascend/cann-9.3.0.P257')
COMMIT = '5297812f0fc35eb63691bf6abf82fa10256cbcbf'


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def build_native_verifier(task, snapshot, env):
    cxx = str(CANN / 'tools/hcc/bin/aarch64-target-linux-gnu-g++')
    runtime_lib = subprocess.check_output([cxx, '-print-file-name=libstdc++.so.6'], text=True).strip()
    so_path = task / 'native-key.so'
    with (task / 'native-key-build.log').open('w') as log:
        p = subprocess.run(
            [
                cxx, '-std=c++20', '-shared', '-fPIC',
                '-I' + str(snapshot / 'third-party/deep-jit/include'),
                str(ROOT / 'build/native_key.cpp'),
                '-Wl,-rpath,' + str(Path(runtime_lib).resolve().parent),
                '-ldl', '-o', str(so_path),
            ],
            env=env, stdout=log, stderr=subprocess.STDOUT, timeout=60,
        )
    assert p.returncode == 0, f'Native verifier build failed: {task}/native-key-build.log'
    fn = ctypes.CDLL(str(so_path)).native_key
    fn.argtypes = [ctypes.c_char_p] * 7
    fn.restype = ctypes.c_char_p
    return fn


def main():
    os.environ.pop('CCC_OVERRIDE_OPTIONS', None)
    cxx = str(CANN / 'tools/hcc/bin/aarch64-target-linux-gnu-g++')
    runtime_lib = subprocess.check_output([cxx, '-print-file-name=libstdc++.so.6'], text=True).strip()
    scratch = ROOT / 'scratch/build'
    scratch.mkdir(parents=True, exist_ok=True)
    build_env = dict(os.environ)
    build_env.pop('CCC_OVERRIDE_OPTIONS', None)
    build_env.update(
        CXX=cxx,
        MAX_JOBS='8',
        DG_USE_LOCAL_VERSION='0',
        PYTHONDONTWRITEBYTECODE='1',
        TMPDIR=str(scratch),
        TMP=str(scratch),
        TEMP=str(scratch),
        TORCH_EXTENSIONS_DIR=str(scratch / 'torch'),
        CPATH='/usr/include',
        LD_LIBRARY_PATH=str(Path(runtime_lib).resolve().parent) + ':' + build_env.get('LD_LIBRARY_PATH', ''),
    )

    task = ROOT / 'dual_v5'
    snapshot = task / 'snapshot'
    cache = task / 'jit'
    began = time.monotonic()
    rec = dict(
        stage='dual_v5_5297812_64p_bs1024_build',
        commit=COMMIT, world=64, num_experts=384, bs=1024, topk=6,
        pod_union_sync=5, combine_urma=True, dispatch_urma_write=False,
        pass_=False, npu_initialized=False,
    )
    host_log = task / 'host-build.log'
    try:
        task.mkdir(parents=True, exist_ok=True)
        cache.mkdir(parents=True, exist_ok=True)
        if not snapshot.exists():
            snapshot.mkdir(parents=True, exist_ok=True)
            with tarfile.open(ROOT / 'dual_v5-source.tar.gz') as archive:
                kwargs = {'filter': 'data'} if 'filter' in inspect.signature(archive.extractall).parameters else {}
                archive.extractall(snapshot, **kwargs)
        if REUSE_CLOCK_CACHE.is_dir():
            for d in REUSE_CLOCK_CACHE.iterdir():
                if d.is_dir() and (d.name.startswith('clock_sync.') or d.name.startswith('clock_sleep_until.')):
                    dst = cache / 'cache' / d.name
                    if not dst.exists():
                        shutil.copytree(d, dst)

        manifest = json.loads((snapshot / 'source-manifest.json').read_text())
        assert manifest['commit'] == COMMIT, f"Commit mismatch: {manifest['commit']} != {COMMIT}"
        for name, digest in manifest['files'].items():
            assert sha(snapshot / name) == digest, f'Source file mismatch: {name}'

        if not list((snapshot / 'deep_gemm').glob('_C*.so')):
            rec['stage'] = 'host_build'
            with host_log.open('w') as out_f:
                p = subprocess.run(
                    [sys.executable, 'setup.py', 'build_ext', '--inplace'],
                    cwd=snapshot, env=build_env, stdout=out_f, stderr=subprocess.STDOUT, timeout=600,
                )
            assert p.returncode == 0, f'Host build failed: {host_log}'
        native_so = next((snapshot / 'deep_gemm').glob('_C*.so'))

        rec['stage'] = 'offline_device_compile'
        cpp = task / 'workspace.cpp'
        exe = task / 'workspace'
        cpp.write_text(
            '#include <cstdio>\n'
            '#include <deep_gemm/layout/mega_moe.hpp>\n'
            'int main() {\n'
            '  using namespace deep_gemm::mega_moe::layout;\n'
            '  Workspace w{Config{64, 384, 1, 1024, 6, 5120, 2304, PodUnionSync::kV5}, 0, false};\n'
            '  std::printf("%u %u %u %u %llu %llu %u %u %u %u\\n",\n'
            '    BLOCK_M, BLOCK_N, BLOCK_K, w.num_max_progress_blocks,\n'
            '    (unsigned long long)w.num_aligned_bytes,\n'
            '    (unsigned long long)w.dispatch_storage.base,\n'
            '    w.dispatch_storage.capacity, w.dispatch_storage.experts,\n'
            '    w.dispatch_storage.hidden, return_batch_width(1024));\n'
            '}\n'
        )
        host_gxx = shutil.which('g++') or '/usr/bin/g++'
        with (task / 'workspace-build.log').open('w') as log:
            p = subprocess.run([host_gxx, '-std=c++20', '-I' + str(snapshot / 'deep_gemm/include'), str(cpp), '-o', str(exe)],
                               stdout=log, stderr=subprocess.STDOUT, timeout=45)
        assert p.returncode == 0, f'Workspace probe failed: {task}/workspace-build.log'
        bm, bn, bk, progress, workspace_bytes, base, capacity, experts, hidden, batch = list(
            map(int, subprocess.check_output([str(exe)], text=True).strip().split())
        )
        assert batch in (1, 4)

        tpl = re.findall(r'std::format\(R"\((.*?)\)"', (snapshot / 'csrc/jit_kernels/mega_moe.hpp').read_text(), re.S)[0]
        clocks = re.findall(r'jit->compile\("([^"]+)", R"\((.*?)\)"\)', (snapshot / 'csrc/jit_kernels/clock_align.hpp').read_text(), re.S)
        assert len(clocks) == 2

        version = re.search(r"__version__\s*=\s*['\"]([^'\"]+)", (snapshot / 'deep_gemm/__init__.py').read_text())[1]
        info = cache_tools.compiler_info(CANN)
        assert 'CCC_OVERRIDE_OPTIONS' not in info['version']
        config = dict(
            python_library_root=str(snapshot / 'deep_gemm'),
            extra_signature=version,
            include_dirs=[str(snapshot / 'deep_gemm/include')],
            include_prefixes=['deep_gemm/'],
        )
        options = dict(
            optimize_level='2',
            arch=3510,
            debug_info=False,
            dump_asm=False,
            bisheng_flags=['--cce-aicore-only', '-mllvm', '-enable-hiipu-vf-loop-unroll', '-mllvm', '-cce-aicore-dcpreload-args=false'],
            linker_flags=['-m', 'aicorelinux', '-Ttext', '0', '--no-mmap-output-file'],
            extra_bisheng_flags=['--cce-disable-vf-stack-reserved-ubuf', '-std=c++20'],
            extra_linker_flags=[],
        )

        kernels = []
        for combine_urma, timer_on in ((True, False), (True, True), (False, False)):
            packed = bool(combine_urma and batch > 1)
            values = [
                bm, bn, bk,
                int(combine_urma), int(packed),
                64, 384, 1, 1024, 6, 5120, 2304,
                'true', progress, 'bfloat16_t', 'false', str(timer_on).lower(),
                5, 'false', 'false',
                base, capacity, experts, hidden,
            ]
            source = tpl.format(*values)
            cur_opt = copy.deepcopy(options)
            if combine_urma:
                cur_opt['extra_bisheng_flags'].append('-std=c++17')
            kernels.append((
                'mega_moe', source, cur_opt,
                dict(
                    bs=1024, block_m=bm, combine_urma=combine_urma, packed_combine=packed,
                    timer=timer_on, dispatch_urma=False, pod_union_sync=5,
                    workspace_bytes=workspace_bytes,
                ),
            ))
        for cname, csrc in clocks:
            kernels.append((cname, csrc, copy.deepcopy(options), dict(clock_alignment=True)))

        native_fn = build_native_verifier(task, snapshot, build_env)
        records = []
        compiled_new = 0
        for kname, ksrc, cur_opt, labels in kernels:
            meta = dict(compiler_info=info, config=config, compiler_options=cur_opt)
            key = cache_tools.cache_key(ksrc, meta)
            entry = f'{kname}.{key}'
            final = cache / 'cache' / entry
            final.parent.mkdir(parents=True, exist_ok=True)
            if (final / '.committed').is_file():
                old_meta = json.loads((final / 'meta.json').read_text())
                old_meta['config'] = config
                (final / 'meta.json').write_text(json.dumps(old_meta, indent=2))
            else:
                compiled_new += 1
                tmp = Path(tempfile.mkdtemp(prefix='offline-', dir=cache))
                (tmp / 'kernel.asc').write_text(ksrc)
                cf, lf = cache_tools.flags(cur_opt)
                cmds = [
                    [info['path'], *cf, '-I' + str(snapshot / 'deep_gemm/include'),
                     '-I' + str(CANN / 'aarch64-linux/asc/include/adv_api'),
                     str(tmp / 'kernel.asc'), '-o', str(tmp / 'kernel.rel.o')],
                    [info['linker_path'], *lf, str(tmp / 'kernel.rel.o'), '-o', str(tmp / 'kernel.o')],
                ]
                with (tmp / 'build.log').open('w') as log:
                    for argv in cmds:
                        log.write(shlex.join(argv) + '\n')
                        log.flush()
                        p = subprocess.run(argv, env=build_env, stdout=log, stderr=subprocess.STDOUT, timeout=240)
                        assert p.returncode == 0, f'offline compile {entry} failed: {tmp}/build.log'
                meta['command'] = ' && '.join(map(shlex.join, cmds))
                (tmp / 'meta.json').write_text(json.dumps(meta, indent=2))
                (tmp / 'kernel.rel.o').unlink()
                (tmp / '.committed').touch()
                tmp.rename(final)

            cf, lf = cache_tools.flags(cur_opt)
            n_args = [
                str(final / 'kernel.asc'), str(snapshot / 'deep_gemm/include'),
                version, info['version'], info['linker_version'],
                ' '.join(cf), ' '.join(lf),
            ]
            assert native_fn(*(v.encode() for v in n_args)).decode() == key, f'Native/Python cache key mismatch: {entry}'
            records.append(dict(entry=entry, sha256=sha(final / 'kernel.o'), native_cache_key_verified=True, **labels))

        view = cache_tools.make_guard(CANN, cache)
        for tool in ('bisheng', 'ld.lld'):
            assert subprocess.run([str(view / 'bin' / tool), '--forbidden-compile'], capture_output=True).returncode == 78

        for name, digest in manifest['files'].items():
            assert sha(snapshot / name) == digest, f'Source modified after build: {name}'

        ready = dict(
            snapshot=str(snapshot),
            extension_sha256=sha(native_so),
            compiler_info=info,
            entries=records,
            runtime_cann=str(view),
            npu_initialized=False,
            runtime_compile_guard_verified=True,
            native_cache_key_check='PASS',
            world=64,
            num_experts=384,
            batch_sizes=[1024],
            topk=6,
            pod_union_sync=5,
            dispatch_urma_write=False,
            profiling_retention='fast_p50_slowest_only',
        )
        (cache / 'prepared.json').write_text(json.dumps(ready, indent=2))

        archive_path = ROOT / 'dual_v5-prepared.tar.gz'
        with tarfile.open(archive_path, 'w:gz', compresslevel=2) as out_tar:
            out_tar.add(snapshot, arcname='dual_v5/snapshot',
                        filter=lambda m: None if '/build/' in m.name or '/__pycache__/' in m.name else m)
            out_tar.add(cache / 'prepared.json', arcname='dual_v5/jit/prepared.json')
            out_tar.add(cache / 'runtime-cann', arcname='dual_v5/jit/runtime-cann')
            for entry in records:
                out_tar.add(cache / 'cache' / entry['entry'], arcname=f'dual_v5/jit/cache/{entry["entry"]}')

        rec.update(
            stage='offline_prepared',
            pass_=True,
            block_m=bm,
            progress_blocks=progress,
            native_sha256=ready['extension_sha256'],
            archive_sha256=sha(archive_path),
            archive_bytes=archive_path.stat().st_size,
            cache_entries=len(records),
            compiled_new=compiled_new,
        )
    except Exception as exc:
        rec.update(error_type=type(exc).__name__, error=str(exc)[-1400:])
        err_logs = [host_log, task / 'workspace-build.log', task / 'native-key-build.log', *sorted((task / 'jit').glob('offline-*/build.log'))]
        rec['first_errors'] = [
            line[:400] for f in err_logs if f.is_file()
            for line in f.read_text(errors='replace').splitlines()
            if any(k in line for k in ['error:', 'fatal error:', 'RuntimeError:'])
        ][:6]
    rec['seconds'] = round(time.monotonic() - began, 2)
    (ROOT / 'build-state.json').write_text(json.dumps(rec, indent=2))
    print(json.dumps(rec))
    return 0 if rec['pass_'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
