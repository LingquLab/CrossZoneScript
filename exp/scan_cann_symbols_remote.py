"""在 180 的其他安装目录只读查找 HCOMM 符号及 SDK 声明。"""
import datetime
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
    command = ['find', *map(str, roots), '-maxdepth', '6', '(', '-type', 'd', '(',
               '-name', pruned[0]]
    for name in pruned[1:]:
        command += ['-o', '-name', name]
    command += [')', '-prune', ')', '-o', '(', '(', '-type', 'd', '-o', '-type', 'l', ')',
                '(', '-iname', '*cann*', '-o', '-iname', '*ascend*', '-o', '-iname', '*hcomm*',
                '-o', '-iname', '*hccl*', ')', '-print', '-prune', ')']
    with (folder / 'directory-search.log').open('wb') as log:
        p = subprocess.run(command, stdout=subprocess.PIPE, stderr=log, timeout=80)
        log.write(p.stdout)
    assert p.returncode == 0, 'directory_discovery_incomplete_read_saved_log'
    candidates = {Path(line).resolve() for line in p.stdout.decode().splitlines() if Path(line).is_dir()}
    for pattern in ('/home/*/cann*', '/home/*/Ascend', '/opt/*cann*', '/usr/local/Ascend',
                    '/root/*cann*', '/data/*cann*', '/mnt/*cann*'):
        candidates.update(Path(name).resolve() for name in glob.glob(pattern) if Path(name).is_dir())
    # 已包含的子目录只查一次，避免对同一 CANN 树反复遍历。
    sdk_roots = []
    for path in sorted(candidates, key=lambda p: (len(p.parts), str(p))):
        if not any(path.is_relative_to(parent) for parent in sdk_roots):
            sdk_roots.append(path)
    assert len(sdk_roots) <= 128, 'too_many_sdk_roots'
    libraries, headers, skipped = set(), set(), []
    deadline = time.monotonic() + 160
    count = 0
    for root in sdk_roots:
        for parent, dirs, files in os.walk(root, followlinks=False):
            assert time.monotonic() < deadline, 'sdk_scan_deadline_reached'
            relative = Path(parent).relative_to(root)
            dirs[:] = [name for name in dirs if name not in pruned and len(relative.parts) < 11]
            for name in files:
                if name.startswith('libhcomm.so'):
                    path = Path(parent) / name
                    if path.is_file():
                        libraries.add(path.resolve())
                elif name.endswith(('.h', '.hpp')) and ('hcomm' in name.lower() or Path(parent).name.lower() == 'hcomm'):
                    path = Path(parent) / name
                    if path.is_file():
                        headers.add(path.resolve())
            count += 1
            assert count <= 200000, 'sdk_directory_budget_reached'
    for pattern in ('/usr/lib64/libhcomm.so*', '/usr/lib/aarch64-linux-gnu/libhcomm.so*',
                    '/home/*/envs/*/lib/libhcomm.so*', '/root/*conda*/envs/*/lib/libhcomm.so*'):
        libraries.update(Path(name).resolve() for name in glob.glob(pattern) if Path(name).is_file())
    assert len(libraries) <= 128 and len(headers) <= 5000, 'symbol_candidate_budget_reached'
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
    complete = all(row['nm_exit_code'] == 0 for row in results)
    result = dict(status='passed' if complete else 'failed', inspection_complete=complete, read_only=True,
                  host='141.61.54.180', required_api=API, library_count=len(results), libraries=results,
                  headers_with_required_api=declaration_headers, headers_checked=len(headers),
                  search_roots=list(map(str, sdk_roots)), directories_checked=count,
                  search_depth_limit=6, sdk_depth_limit=11, full_filesystem_search=False,
                  large_headers_skipped=skipped, npu_tests_run=False, environment_changed=False,
                  log_dir=str(folder))
    (folder / 'results.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
