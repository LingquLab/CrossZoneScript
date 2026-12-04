"""节点端只准备和发布已校验安装包，不覆盖未知文件。"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil

PKG = Path('/home/c00996840/pkg')
DOWNLOADS = PKG / 'installers/cann-9.3.0-weekly.20261202.01'


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(8388608), b''):
            value.update(chunk)
    return value.hexdigest()


def main():
    report = dict(status='failed', npu_tests_run=False)
    try:
        assert os.geteuid() == 0 and os.uname().machine == 'aarch64'
        assert re.fullmatch(r'weekly93-rollout-[0-9_]+', PAYLOAD['run_id'])
        assert PAYLOAD['action'] in ('prepare', 'publish')
        assert not PKG.is_symlink() and not DOWNLOADS.is_symlink()
        PKG.mkdir(exist_ok=True)
        assert shutil.disk_usage(PKG).free >= 40 * 1024 ** 3, 'insufficient_installation_space'
        DOWNLOADS.mkdir(parents=True, exist_ok=True)
        missing = []
        for row in PAYLOAD['packages']:
            assert row['name'] in (
                'Ascend-cann-toolkit_9.3.0~weekly.20261202.01_linux-aarch64.run',
                'Ascend-cann-950-ops_9.3.0~weekly.20261202.01_linux-aarch64.run')
            destination = DOWNLOADS / row['name']
            incoming = DOWNLOADS / (row['name'] + '.incoming-' + PAYLOAD['run_id'])
            if destination.exists():
                assert destination.is_file() and not destination.is_symlink()
                assert destination.stat().st_size == row['bytes'] and digest(destination) == row['sha256'], 'existing_package_content_mismatch'
                continue
            assert not destination.is_symlink()
            if PAYLOAD['action'] == 'prepare':
                assert not incoming.exists() and not incoming.is_symlink(), 'existing_incoming_requires_inspection'
                missing.append(dict(name=row['name'], incoming=str(incoming)))
            else:
                assert incoming.is_file() and not incoming.is_symlink()
                assert incoming.stat().st_size == row['bytes'] and digest(incoming) == row['sha256'], 'transferred_package_hash_mismatch'
                # link 保证目标已被其他进程创建时不会被覆盖。
                os.link(incoming, destination)
                incoming.unlink()
        report.update(status='passed', packages_ready=PAYLOAD['action'] == 'publish',
                      missing=missing, destination=str(DOWNLOADS))
    except Exception as exc:
        report.update(error_type=type(exc).__name__,
            reason=str(exc)[:160] if isinstance(exc, AssertionError) else 'read_node_package_log')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
