"""PC下载固定aarch64/CPython3.12兼容wheel，核对PyPI公布SHA256；不安装。"""
import hashlib
import json
from pathlib import Path
import re
import ssl
import sys
import time
import urllib.request

root = Path.cwd() / 'run/pr3-container-build-84048d5e3053/offline-dependencies'
root.mkdir(exist_ok=False)
report = dict(action='prepare_offline_parser_dependencies', log_dir=str(root), files=[], npu_tests_run=False)
deadline = time.monotonic() + 145
context = ssl._create_unverified_context()


def compatible(filename):
    if not filename.endswith('.whl') or 'aarch64' not in filename or 'manylinux' not in filename:
        return False
    python, abi, platform = filename[:-4].rsplit('-', 3)[1:]
    if python == 'cp312' and abi in ('cp312', 'abi3'):
        return True
    match = re.fullmatch(r'cp(3\d+)', python)
    return bool(match and abi == 'abi3' and int(match.group(1)) <= 312)


try:
    for name, version in (('tree-sitter', '0.27.0'), ('tree-sitter-cpp', '0.23.4')):
        with urllib.request.urlopen('https://pypi.org/pypi/' + name + '/' + version + '/json',
                                    context=context, timeout=20) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
        assert len(raw) <= 2 * 1024 * 1024, 'metadata_too_large'
        metadata = json.loads(raw)
        candidates = [row for row in metadata['urls'] if compatible(row['filename']) and not row.get('yanked')]
        assert candidates, 'compatible_pinned_wheel_not_found'
        selected = sorted(candidates, key=lambda row: row['filename'])[0]
        assert selected['url'].startswith('https://files.pythonhosted.org/'), 'unexpected_download_host'
        path = root / selected['filename']
        assert path.parent == root and selected['size'] <= 25 * 1024 * 1024
        digest = hashlib.sha256()
        size = 0
        with urllib.request.urlopen(selected['url'], context=context, timeout=30) as response, path.open('xb') as saved:
            while True:
                assert time.monotonic() < deadline, 'download_deadline_reached'
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                assert size <= 25 * 1024 * 1024
                digest.update(chunk)
                saved.write(chunk)
        assert size == selected['size'] and digest.hexdigest() == selected['digests']['sha256'], 'wheel_checksum_mismatch'
        report['files'].append(dict(name=name, version=version, path=str(path), size=size, sha256=digest.hexdigest()))
    report.update(status='passed', tls_policy='download-local certificate bypass; existing proxy environment inherited; PyPI SHA256 verified')
except Exception as exc:
    report.update(status='failed', error_type=type(exc).__name__,
                  reason=str(exc) if isinstance(exc, AssertionError) else 'download_failed_no_install_performed')
(root / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report))
sys.exit(0 if report['status'] == 'passed' else 1)
