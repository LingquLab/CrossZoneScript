"""在 180 的其他安装目录只读查找 HCOMM 符号及 SDK 声明。"""
import datetime
import concurrent.futures
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

API = 'HcommChannelGetRemoteMems'
ALTERNATIVE = 'HcclChannelGetRemoteMems'
ROOT = Path('/home/c00996840/ai/exp')


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1048576), b''):
            value.update(chunk)
    return value.hexdigest()


def main():
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    folder = ROOT / 'run/scripts' / ('cann-symbol-search-' + stamp)
    folder.mkdir()
    roots = [Path(p) for p in ('/usr/local', '/opt', '/home', '/root', '/data', '/mnt') if Path(p).is_dir()]
    # 只查找 SDK/组件目录名；跳过凭据、包缓存、权重和数据目录。
    pruned = ('.git', '.ssh', '.gnupg', 'node_modules', '.cache', 'site-packages',
              'pkgs', 'weights', 'datasets', 'docker', 'overlay2')
    def discover(root):
        command = ['find', str(root), '-maxdepth', '3', '(', '-type', 'd', '(', '-name', pruned[0]]
        for name in (*pruned[1:], 'weight', 'checkpoints'):
            command += ['-o', '-name', name]
        command += [')', '-prune', ')', '-o', '(', '(', '-type', 'd', '-o', '-type', 'l', ')',
                    '(', '-iname', '*cann*', '-o', '-iname', '*ascend*', '-o', '-iname', '*hcomm*',
                    '-o', '-iname', '*hccl*', ')', '-print', '-prune', ')']
        with (folder / ('directory-' + root.name + '.log')).open('wb') as log:
            try:
                p = subprocess.run(command, stdout=subprocess.PIPE, stderr=log, timeout=12)
                raw, code, timed_out = p.stdout, p.returncode, False
            except subprocess.TimeoutExpired as exc:
                raw, code, timed_out = exc.stdout or b'', None, True
            log.write(raw)
        return dict(root=str(root), exit_code=code, timed_out=timed_out,
                    paths=[line for line in raw.decode(errors='replace').splitlines() if line.startswith('/')])
    reused_discovery = globals().get('REUSE_DISCOVERY', False)
    if reused_discovery:
        saved = sorted(path for path in (ROOT / 'run/scripts').glob('cann-symbol-search-*')
                       if path != folder and (path / 'directory-home.log').is_file())
        assert saved, 'saved_directory_discovery_missing'
        previous = saved[-1]
        discovery = []
        for path in sorted(previous.glob('directory-*.log')):
            assert path.stat().st_size <= 33554432, 'saved_discovery_log_too_large'
            lines = path.read_text(errors='replace').splitlines()
            discovery.append(dict(root='/' + path.stem.removeprefix('directory-'), exit_code=None,
                timed_out=None, saved_log=str(path),
                paths=[line for line in lines if line.startswith('/')]))
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            discovery = list(pool.map(discover, roots))
    candidates = {Path(line).resolve() for row in discovery for line in row['paths'] if Path(line).is_dir()}
    # 这些是已知安装根，仅对目录本身及其 SDK 子目录做限定检查。
    for name in ('/usr/local/Ascend', '/home/Ascend', '/home/00949074/cann', '/opt/Ascend', '/root/Ascend'):
        if Path(name).is_dir():
            candidates.add(Path(name).resolve())
    # 已包含的子目录只查一次，避免对同一 CANN 树反复遍历。
    sdk_roots = []
    for path in sorted(candidates, key=lambda p: (len(p.parts), str(p))):
        if not any(path.is_relative_to(parent) for parent in sdk_roots):
            sdk_roots.append(path)
    # 候选目录不是实际 SDK；允许逐一检查浅层标准布局，再对真实库去重和限额。
    assert len(sdk_roots) <= 4096, 'directory_candidate_budget_reached'
    libraries, headers, skipped = set(), set(), []
    deadline = time.monotonic() + 160
    count = 0
    sdk_checks = []
    for root in sdk_roots:
        assert time.monotonic() < deadline, 'sdk_scan_deadline_reached'
        # 直接检查常见 SDK 布局，避免进入 opp 下大量算子文件。
        layouts = [root]
        for pattern in ('*cann*', '*toolkit*', 'latest', 'ascend-toolkit/*', 'cann/*'):
            layouts.extend(path.resolve() for path in root.glob(pattern) if path.is_dir())
        for sdk in sorted(set(layouts)):
            for relative in ('lib64', 'lib', 'aarch64-linux/lib64', 'hcomm/lib64'):
                for path in (sdk / relative).glob('libhcomm.so*'):
                    if path.is_file():
                        libraries.add(path.resolve())
            for relative in ('include/hcomm', 'aarch64-linux/include/hcomm', 'pkg_inc/hcomm', 'aarch64-linux/pkg_inc/hcomm'):
                directory = sdk / relative
                if directory.is_dir():
                    for path in directory.glob('*.h'):
                        if path.is_file():
                            headers.add(path.resolve())
            count += 1
        sdk_checks.append(dict(root=str(root), layouts_checked=len(set(layouts))))
    for pattern in ('/usr/lib64/libhcomm.so*', '/usr/lib/aarch64-linux-gnu/libhcomm.so*',
                    '/home/*/envs/*/lib/libhcomm.so*', '/root/*conda*/envs/*/lib/libhcomm.so*'):
        libraries.update(Path(name).resolve() for name in glob.glob(pattern) if Path(name).is_file())
    assert len(libraries) <= 256 and len(headers) <= 20000, 'symbol_candidate_budget_reached'
    symbol_cache, results, declaration_headers = {}, [], []
    for path in sorted(headers):
        assert time.monotonic() < deadline, 'header_scan_deadline_reached'
        if path.stat().st_size > 2097152:
            skipped.append(str(path))
            continue
        raw = path.read_bytes()
        if API.encode() not in raw:
            continue
        text = raw.decode(errors='replace')
        prototype = re.search(r'(?m)^[ \t]*(?:extern\s*"C"\s*)?(?:\w+\s+)*' + API + r'\s*\([^;{}]*\)\s*;', text)
        declaration_headers.append(dict(path=str(path), sha256=hashlib.sha256(raw).hexdigest(),
            prototype_found=prototype is not None,
            prototype=' '.join(prototype.group(0).split())[:500] if prototype else None))
    for path in sorted(libraries):
        assert time.monotonic() < deadline, 'library_scan_deadline_reached'
        sha = digest(path)
        if sha not in symbol_cache:
            with (folder / ('symbols-' + sha[:12] + '.log')).open('wb') as log:
                p = subprocess.run(['nm', '-D', '--defined-only', str(path)], stdout=subprocess.PIPE, stderr=log, timeout=15)
                log.write(p.stdout)
            names = {line.rsplit(None, 1)[-1].split('@')[0] for line in p.stdout.decode(errors='replace').splitlines() if line.strip()}
            symbol_cache[sha] = dict(nm_exit_code=p.returncode, required_api_exported=API in names,
                                     hccl_alternative_exported=ALTERNATIVE in names)
        sdk = path.parent.parent
        if sdk.name in ('aarch64-linux', 'x86_64-linux'):
            sdk = sdk.parent
        versions = []
        for relative in ('share/info/hcomm/version.info', 'share/info/hccl/version.info', 'version.info', 'version.cfg'):
            metadata = sdk / relative
            if metadata.is_file() and metadata.stat().st_size <= 65536:
                versions.extend(line.strip()[:180] for line in metadata.read_text(errors='replace').splitlines()
                                if re.match(r'(?i)^(version|timestamp|package_version|commit|git_commit)\s*[:=]', line.strip()))
        results.append(dict(path=str(path), inferred_sdk_root=str(sdk), sha256=sha, versions=list(dict.fromkeys(versions))[:6],
            matching_headers=[row for row in declaration_headers if Path(row['path']).is_relative_to(sdk)], **symbol_cache[sha]))
    complete = bool(results) and all(row['nm_exit_code'] == 0 for row in results)
    result = dict(status='passed' if complete else 'failed', inspection_complete=complete, read_only=True,
                  host='141.61.54.180', required_api=API, library_count=len(results), libraries=results,
                  headers_with_required_api=declaration_headers, headers_checked=len(headers),
                  search_roots=list(map(str, sdk_roots)), sdk_layouts_checked=count, sdk_checks=sdk_checks,
                  directory_discovery=[{k:v for k,v in row.items() if k!='paths'} for row in discovery],
                  directory_discovery_complete=all(row['exit_code']==0 and not row['timed_out'] for row in discovery),
                  reused_saved_discovery=reused_discovery,
                  search_depth_limit=3, search_scope='discovered_and_known_sdk_layouts', full_filesystem_search=False,
                  large_headers_skipped=skipped, npu_tests_run=False, environment_changed=False,
                  log_dir=str(folder))
    (folder / 'results.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    # 完整路径清单保留绿区；跨区只返回按真实二进制内容去重的变体与少量别名。
    variants = []
    for sha, symbols in symbol_cache.items():
        aliases = [row for row in results if row['sha256'] == sha]
        variants.append(dict(sha256=sha, paths=[r['path'] for r in aliases[:8]],
            alias_count=len(aliases), versions=sorted({v for r in aliases for v in r['versions']}), **symbols))
    exported = {key: result[key] for key in ('status', 'inspection_complete', 'read_only', 'host',
        'required_api', 'library_count', 'headers_checked', 'sdk_layouts_checked',
        'directory_discovery_complete', 'reused_saved_discovery', 'search_scope',
        'full_filesystem_search', 'npu_tests_run', 'environment_changed', 'log_dir')}
    exported.update(library_variants=variants, headers_with_required_api=declaration_headers[:24],
                    header_match_count=len(declaration_headers), candidate_sdk_roots=len(sdk_roots))
    print(json.dumps(exported))
    return 0 if complete else 1


if __name__ == '__main__':
    try:
        code = main()
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print(json.dumps(dict(status='failed', phase='cann_symbol_search', error_type=type(exc).__name__,
            reason=str(exc)[:160] if isinstance(exc, AssertionError) else 'read_saved_search_log',
            read_only=True, npu_tests_run=False)))
        code = 1
    raise SystemExit(code)
