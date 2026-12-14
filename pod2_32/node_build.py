"""在 /home/cyj 中准备两个 EP32 构建；保留原始 kernel 文件。"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys

ROOT = Path('/home/cyj/combine32-compare')
PREVIOUS = Path('/home/cyj/verified32-sentinel')
SOURCE = Path('/home/cyj/DeepGEMM-Ascend')
TILEXR = Path('/home/cyj/TileXR')
BASELINE = '2e382568da63fe28f45f4397949465a0d20980e1'
SENTINEL = '6d2993886ed248f7c0425550a989406ffdb8d777'
TILE_PIN = '365cb557d05ffa9d94e5d04b41596d08a3df0385'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def git_head(directory):
    gitdir = directory / '.git'
    if gitdir.is_file():
        gitdir = (directory / gitdir.read_text().strip().split(': ', 1)[1]).resolve()
    head = (gitdir / 'HEAD').read_text().strip()
    if head.startswith('ref: '):
        ref = head[5:]
        if (gitdir / ref).is_file():
            return (gitdir / ref).read_text().strip()
        for row in (gitdir / 'packed-refs').read_text().splitlines():
            if row.endswith(' ' + ref):
                return row.split()[0]
        raise RuntimeError('REF_NOT_FOUND')
    return head


def change(text, old, new):
    assert text.count(old) == 1, 'PATCH_CONTEXT_' + old[:65]
    return text.replace(old, new)


def prepare(variant):
    target = ROOT / variant
    manifest = target / 'ep32-build-source.json'
    if manifest.exists():
        saved = json.loads(manifest.read_text())
        assert saved['original_revision'] == (SENTINEL if variant == 'sentinel' else BASELINE)
        assert all(digest(target / name) == value for name, value in saved['kernel_sha256'].items())
        return target
    assert not target.exists(), 'EXISTING_UNVERIFIED_SOURCE_' + variant
    if variant == 'sentinel':
        shutil.copytree(SOURCE, target, ignore=shutil.ignore_patterns('.git', '__pycache__', '*.egg-info', '*.so', '*.o'))
    else:
        target.mkdir()
        archive = ROOT / 'recipe/original-2e382568.tar'
        assert digest(archive) == '33d4cc4172284be6020c38a2c4cfce4300d0de694b1caac4b6ddf5cd238d4b5f'
        sp.run(['tar', '-xf', str(archive), '-C', str(target)], check=True)
        for name in ('deep-jit', 'magic_enum'):
            dependency = target / 'third-party' / name
            if dependency.exists():
                assert dependency.is_dir() and not any(dependency.iterdir())
                dependency.rmdir()
            shutil.copytree(SOURCE / 'third-party' / name, dependency, ignore=shutil.ignore_patterns('.git', '__pycache__'))
    kernel_root = target / 'deep_gemm/include'
    kernels = {str(path.relative_to(target)): digest(path) for path in kernel_root.rglob('*') if path.is_file()}
    # 两版共用同一 Host 适配桥；Combine-only 不发起 Dispatch 请求。
    bridge = (SOURCE / 'csrc/backends/tilexr_dispatch.hpp').read_text()
    bridge = change(bridge, '(args->ranks == 8 or args->ranks == 16)', '(args->ranks == 8 or args->ranks == 16 or args->ranks == 32)')
    bridge = change(bridge, 'needs EP8/16 and', 'needs EP8/16/32 and')
    (target / 'csrc/backends/tilexr_dispatch.hpp').write_text(bridge)
    api = target / 'csrc/apis/mega_moe.hpp'
    text = api.read_text()
    if variant == 'sentinel':
        text = change(text, '(peers.size() == 8 or peers.size() == 16)', '(peers.size() == 8 or peers.size() == 16 or peers.size() == 32)')
    else:
        text = change(text, 'rank < peers.size() and peers.size() == 16', 'rank < peers.size() and (peers.size() == 16 or peers.size() == 32)')
    text = change(text, 'config.num_ranks == 16 or config.num_ranks == 2 * kNumAICores', 'config.num_ranks == 16 or config.num_ranks == 32 or config.num_ranks == 2 * kNumAICores')
    api.write_text(text)
    clock = target / 'csrc/apis/tilexr_clock.hpp'
    text = clock.read_text()
    if variant == 'sentinel':
        text = change(text, '(world == 8 || world == 16)', '(world == 8 || world == 16 || world == 32)')
    else:
        text = change(text, 'world == 16 &&', '(world == 16 || world == 32) &&')
    clock.write_text(text)
    aclnn = target / 'csrc/apis/aclnn.hpp'
    text = change(aclnn.read_text(), '#include <aclnnop/aclnn_gemm_syrk.h>\n', '')
    start = text.index('static void batched_syrk(')
    end = text.index('\nstatic void batched_symm(', start)
    text = text[:start] + 'static void batched_syrk(const torch::Tensor&, const torch::Tensor&) {\n    throw std::runtime_error("batched_syrk unsupported by CANN 9.2.1");\n}\n' + text[end:]
    aclnn.write_text(text)
    assert all(digest(target / name) == value for name, value in kernels.items())
    manifest.write_text(json.dumps(dict(original_revision=SENTINEL if variant == 'sentinel' else BASELINE,
        tilexr=TILE_PIN, kernel_sha256=kernels, local_host_changes=['EP32 TileXR bridge guards', 'EP32 borrowed clock mailbox guard', 'CANN921 batched_syrk unavailable'],
        test_mode='combine-only; no Dispatch traffic or GEMM compute'), indent=2))
    return target


def run_build(variant, source):
    log = ROOT / 'logs' / (variant + '-build.log')
    script = '''set -eo pipefail
source /home/cyj/verified32-sentinel/env.sh
work=/home/cyj/combine32-compare
export HOME="$work/home" TMPDIR="$work/tmp" XDG_CACHE_HOME="$work/cache" XDG_CONFIG_HOME="$work/config"
export CPATH="/usr/include${CPATH:+:$CPATH}" MAX_JOBS=3 DG_SKIP_BUILD=0 DG_USE_LOCAL_VERSION=0
export CC="$ASCEND_HOME_PATH/tools/hcc/bin/aarch64-target-linux-gnu-gcc"
export CXX="$ASCEND_HOME_PATH/tools/hcc/bin/aarch64-target-linux-gnu-g++"
export PYTHONPATH="$work/VARIANT"
cd "$work/VARIANT"
python3 setup.py build_ext --build-lib "$work/VARIANT-lib" --build-temp "$work/VARIANT-obj"
cp "$work/VARIANT-lib/deep_gemm/"_C*.so "$work/VARIANT/deep_gemm/"
python3 -c 'import deep_gemm; print("IMPORT_OK",deep_gemm._C.__file__)'
'''.replace('VARIANT', variant)
    with log.open('w') as stream:
        result = sp.run(['bash', str(PREVIOUS / 'run-image.sh'), '/bin/bash', '-c', script], stdout=stream, stderr=sp.STDOUT, timeout=600)
    if result.returncode:
        rows = [row for row in log.read_text(errors='replace').splitlines() if any(k in row for k in ('fatal error:', 'error:', 'Error ', 'AssertionError'))]
        print(json.dumps(dict(variant=variant, build='FAIL', exit_code=result.returncode, errors=rows[:4])))
        return False
    for sub, source_path in [('install', ROOT / 'install'), ('TileXR/include/tilexr', TILEXR / 'include/tilexr'),
                             ('TileXR/include/deep_gemm', source / 'deep_gemm/include/deep_gemm')]:
        link = ROOT / (variant + '-work') / sub
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink():
            assert link.resolve() == source_path.resolve()
        else:
            assert not link.exists()
            link.symlink_to(source_path, target_is_directory=True)
    print(json.dumps(dict(variant=variant, build='OK', native_kernel_sources='UNCHANGED', import_ok=True)))
    return True


def main():
    ROOT.mkdir(exist_ok=True)
    for sub in ('logs', 'home', 'tmp', 'cache', 'config'):
        (ROOT / sub).mkdir(exist_ok=True)
    assert git_head(SOURCE) == SENTINEL and git_head(TILEXR) == TILE_PIN
    targets = {variant: prepare(variant) for variant in ('sentinel', 'original')}
    script = '''set -eo pipefail
source /home/cyj/verified32-sentinel/env.sh
work=/home/cyj/combine32-compare
export HOME="$work/home" TMPDIR="$work/tmp" XDG_CACHE_HOME="$work/cache" XDG_CONFIG_HOME="$work/config"
cmake=/home/cyj/tools/cmake-3.31.8/bin/cmake
if [[ ! -x "$cmake" ]]; then cmake=$(command -v cmake); fi
"$cmake" -S /home/cyj/TileXR -B "$work/tilexr-build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$work/install" -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_MEGA_MOE=OFF -DTILEXR_BUILD_TESTS=OFF -DBUILD_TESTING=OFF
"$cmake" --build "$work/tilexr-build" -j 3
"$cmake" --install "$work/tilexr-build"
'''
    with (ROOT / 'logs/tilexr-build.log').open('w') as stream:
        result = sp.run(['bash', str(PREVIOUS / 'run-image.sh'), '/bin/bash', '-c', script], stdout=stream, stderr=sp.STDOUT, timeout=600)
    assert result.returncode == 0, 'TILEXR_BUILD_FAILED'
    assert (ROOT / 'install/lib64/libtile-comm.so').is_file()
    print('TILEXR_BUILD_OK')
    results = [run_build(variant, target) for variant, target in targets.items()]
    mounts = sum('/home/cyj/verified32-sentinel/.image-run.' in row for row in Path('/proc/self/mountinfo').read_text().splitlines())
    print('TEMPORARY_MOUNTS', mounts)
    assert mounts == 0
    return 0 if all(results) else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print('BUILD_PREPARATION_ERROR', type(error).__name__, str(error)[:180])
        sys.exit(1)
