"""在任务目录扩展 shared QP 注册容量；只构建 Host 库，不改内核。"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys

ROOT = Path('/home/cyj/combine32-compare')
SCOPE = ROOT / 'randomshift1215large/capacity'
RECIPE = ROOT / 'randomshift1215large/recipe'
SOURCE = Path('/home/cyj/TileXR')
PIN = '365cb557d05ffa9d94e5d04b41596d08a3df0385'
DATA_MIB = 2432
API = 'TileXRCommInitRankWithSharedQpDomainSize'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def git_head(directory):
    gitdir = directory / '.git'
    if gitdir.is_file():
        gitdir = (directory / gitdir.read_text().strip().split(': ', 1)[1]).resolve()
    head = (gitdir / 'HEAD').read_text().strip()
    if not head.startswith('ref: '):
        return head
    ref = head[5:]
    common = (gitdir / 'commondir')
    common = (gitdir / common.read_text().strip()).resolve() if common.is_file() else gitdir
    for root in (gitdir, common):
        if (root / ref).is_file():
            return (root / ref).read_text().strip()
        packed = root / 'packed-refs'
        if packed.is_file():
            for row in packed.read_text().splitlines():
                if row.endswith(' ' + ref):
                    return row.split()[0]
    raise RuntimeError('SOURCE_REF_NOT_FOUND')


def once(text, old, new):
    assert text.count(old) == 1, 'CAPACITY_PATCH_CONTEXT_' + old[:70]
    return text.replace(old, new)


def patch_host(header, wrapper):
    declaration = 'int TileXRCommInitRankWithSharedQpDomain(int commDomain, int rankSize, int rank, TileXRCommPtr *comm);'
    header = once(header, declaration, declaration + '\n// 指定 shared QP data 容量，保留原注册及映射路径。\n'
        + 'int ' + API + '(int commDomain, int bufferSize, int rankSize, int rank, TileXRCommPtr *comm);')
    marker = '\nint TileXRCommInitRankMemoryDomain(\n'
    function = '''
// 注册长度使用 uint32_t，包含 4 MiB flag 区后仍须小于 4 GiB。
int TileXRCommInitRankWithSharedQpDomainSize(
    int commDomain, int bufferSize, int rankSize, int rank, TileXRCommPtr *comm)
{
    if (bufferSize < TILEXR_COMM_BUFFER_SIZE || bufferSize > 4091) {
        if (comm != nullptr) { *comm = nullptr; }
        return TILEXR_ERROR_INTERNAL;
    }
    return CommInitRankWithDomainConfig(
        commDomain, bufferSize, rankSize, rank, true, false, comm);
}
'''
    wrapper = once(wrapper, marker, function + marker)
    return header, wrapper


def domain_module(source):
    text = source.split('\n\ndef test(', 1)[0]
    text = once(text, "str(prefix / 'lib64/libtile-comm.so')", repr(str(SCOPE / 'install/lib64/libtile-comm.so')))
    text = once(text,
        'self.library.TileXRCommInitRankWithSharedQpDomain.argtypes = [ct.c_int, ct.c_int, ct.c_int, ct.POINTER(ct.c_void_p)]',
        'self.library.' + API + '.argtypes = [ct.c_int, ct.c_int, ct.c_int, ct.c_int, ct.POINTER(ct.c_void_p)]')
    text = once(text,
        'self.library.TileXRCommInitRankWithSharedQpDomain(domain, group.size(), group.rank(), ct.byref(self.comm))',
        'self.library.' + API + '(domain, ' + str(DATA_MIB) + ', group.size(), group.rank(), ct.byref(self.comm))')
    text = once(text, '        try:\n            status = self.library.',
        '        assert self.bytes <= ' + str(DATA_MIB * 1024**2) + ", 'WORKSPACE_EXCEEDS_REGISTRATION'\n"
        + '        try:\n            status = self.library.')
    compile(text, '<capacity-domain>', 'exec')
    return text


def ensure_quiescent():
    assert not any('/home/cyj/verified32-sentinel/.image-run.' in row
        for row in Path('/proc/self/mountinfo').read_text().splitlines()), 'TASK_MOUNTS_STILL_ACTIVE'
    holders = []
    for path in Path('/proc').iterdir():
        if not path.name.isdigit() or int(path.name) == __import__('os').getpid():
            continue
        try:
            root = str((path / 'root').resolve(strict=True))
            cwd = str((path / 'cwd').resolve(strict=True))
            if root.startswith('/home/cyj/verified32-sentinel/.image-run.') or cwd.startswith(str(ROOT) + '/'):
                holders.append(path.name)
        except (OSError, RuntimeError):
            pass
    assert not holders, 'TASK_PROCESSES_STILL_ACTIVE'


def preserve_failed():
    case = ROOT / 'pr3-32p-bs1024-randomshift1215large-perf-mte'
    saved = []
    for rank in range(4):
        output = case / ('node' + str(rank))
        if not output.is_dir():
            continue
        if (output / 'exit').read_text().strip() == '0':
            continue
        assert (output / 'exit').read_text().strip() == '1'
        assert 'TileXR remote registration does not cover Dispatch workspace' in (output / 'run.log').read_text(errors='replace')
        assert not any(re.fullmatch(r'rank\d{2}\.json', path.name) or path.suffix == '.npy' for path in output.iterdir())
        destination = output.with_name(output.name + '.registration-capacity-attempt1')
        assert not destination.exists(), 'FAILED_RESULT_ARCHIVE_ALREADY_EXISTS'
        output.rename(destination)
        saved.append(destination.name)
    return saved


def main():
    ensure_quiescent()
    SCOPE.mkdir(parents=True, exist_ok=True)
    RECIPE.mkdir(parents=True, exist_ok=True)
    baseline = ROOT / 'install/lib64/libtile-comm.so'
    baseline_sha = digest(baseline)
    target = SCOPE / 'TileXR'
    library = SCOPE / 'install/lib64/libtile-comm.so'
    manifest = SCOPE / 'manifest.json'
    if manifest.exists():
        info = json.loads(manifest.read_text())
        assert info['tilexr'] == PIN and info['data_mib'] == DATA_MIB
        assert info['baseline_library_sha256'] == baseline_sha and info['library_sha256'] == digest(library)
        assert all(digest(target / name) == value for name, value in info['changed_host_sha256'].items())
    else:
        if not target.exists():
            # 从绿区已有仓库复制，构建目录与未跟踪产物不进入新副本。
            assert git_head(SOURCE) == PIN, 'TILEXR_SOURCE_REVISION_MISMATCH'
            shutil.copytree(SOURCE, target, ignore=shutil.ignore_patterns('.git', '__pycache__', 'build', 'install', '*.so', '*.o'))
            header = target / 'include/tilexr/comm/api.h'
            wrapper = target / 'src/comm/comm_wrap.cpp'
            before = {str(path.relative_to(target)): digest(path) for path in target.rglob('*') if path.is_file()}
            h, c = patch_host(header.read_text(), wrapper.read_text())
            header.write_text(h); wrapper.write_text(c)
            modified = {name for name, sha in before.items() if digest(target / name) != sha}
            assert modified == {'include/tilexr/comm/api.h', 'src/comm/comm_wrap.cpp'}
            (SCOPE / 'source-before.json').write_text(json.dumps(before))
        before = json.loads((SCOPE / 'source-before.json').read_text())
        changed = {'include/tilexr/comm/api.h', 'src/comm/comm_wrap.cpp'}
        assert all(digest(target / name) == sha for name, sha in before.items() if name not in changed)
        assert API in (target / 'src/comm/comm_wrap.cpp').read_text()
        script = '''set -eo pipefail
source /home/cyj/verified32-sentinel/env.sh
export HOME=/home/cyj/combine32-compare/home TMPDIR=/home/cyj/combine32-compare/tmp
export XDG_CACHE_HOME=/home/cyj/combine32-compare/cache XDG_CONFIG_HOME=/home/cyj/combine32-compare/config
cmake=/home/cyj/tools/cmake-3.31.8/bin/cmake
scope=/home/cyj/combine32-compare/randomshift1215large/capacity
"$cmake" -S "$scope/TileXR" -B "$scope/build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$scope/install" -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_MEGA_MOE=OFF -DTILEXR_BUILD_TESTS=OFF -DBUILD_TESTING=OFF
"$cmake" --build "$scope/build" -j 3
"$cmake" --install "$scope/build"
'''
        with (SCOPE / 'build.log').open('w') as stream:
            result = sp.run(['bash', '/home/cyj/verified32-sentinel/run-image.sh', '/bin/bash', '-c', script],
                stdout=stream, stderr=sp.STDOUT, timeout=900)
        if result.returncode:
            lines = (SCOPE / 'build.log').read_text(errors='replace').splitlines()
            evidence = [line[:300] for line in lines if 'error:' in line or 'Error ' in line or 'FAILED' in line]
            raise RuntimeError('CAPACITY_HOST_BUILD_FAILED ' + '; '.join(evidence[:3]))
        symbols = sp.run(['readelf', '-Ws', str(library)], capture_output=True, text=True, check=True)
        assert any(API in row and ' UND ' not in row for row in symbols.stdout.splitlines()), 'CAPACITY_SYMBOL_MISSING'
        assert all(digest(target / name) == sha for name, sha in before.items() if name not in changed)
        info = dict(tilexr=PIN, data_mib=DATA_MIB, flag_bytes=4*1024**2, registration_bytes=(DATA_MIB+4)*1024**2,
            library=str(library), library_sha256=digest(library), baseline_library_sha256=baseline_sha,
            changed_host_sha256={name:digest(target/name) for name in changed}, native_kernel_sources='UNCHANGED')
        manifest.write_text(json.dumps(info, indent=2))
    for variant in ('original', 'sentinel'):
        source = ROOT / variant / 'tests/megamoe_tilexr_dispatch.py'
        provenance = json.loads((ROOT / variant / 'ep32-build-source.json').read_text())
        assert all(digest(ROOT / variant / name) == sha for name, sha in provenance['kernel_sha256'].items())
        (RECIPE / ('capacity_' + variant + '.py')).write_text(domain_module(source.read_text()))
    assert (DATA_MIB + 4)*1024**2 < 2**32 and digest(baseline) == baseline_sha
    archived = preserve_failed()
    ensure_quiescent()
    print(json.dumps(dict(stage='CAPACITY_HOST_READY', data_mib=DATA_MIB, registration_bytes=info['registration_bytes'],
        new_api=API, baseline_unchanged=True, native_kernel_sources='UNCHANGED', archived=archived,
        library_sha256=info['library_sha256'])), flush=True)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(stage='CAPACITY_HOST_FAILED', error=type(error).__name__, detail=str(error)[:950])), flush=True)
        raise SystemExit(1)
