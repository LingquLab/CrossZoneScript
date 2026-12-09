"""在PC下载目标Linux wheel并核对marker闭包；不安装或导入目标包。"""
from email.parser import Parser
import os
from pathlib import Path
import subprocess
import sys
import time
import zipfile

try:
    from packaging.markers import default_environment
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    from packaging.version import Version
except ImportError:
    from pip._vendor.packaging.markers import default_environment
    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.utils import canonicalize_name
    from pip._vendor.packaging.version import Version


def metadata_for(wheels):
    metadata = {}
    for file in Path(wheels).glob('*.whl'):
        with zipfile.ZipFile(file) as wheel:
            member = next(name for name in wheel.namelist() if name.endswith('.dist-info/METADATA'))
            parsed = Parser().parsestr(wheel.read(member).decode())
        name = canonicalize_name(parsed['Name'])
        assert name not in metadata, 'ambiguous_cached_package_version'
        metadata[name] = parsed
    return metadata


def download(wheels, log_dir, specifications, seconds=600):
    deadline = time.monotonic() + seconds
    target = default_environment()
    target.update(os_name='posix', sys_platform='linux', platform_system='Linux', platform_machine='aarch64',
        python_version='3.11', python_full_version='3.11.6', implementation_name='cpython',
        implementation_version='3.11.6', platform_python_implementation='CPython', extra='')
    base = [sys.executable, '-m', 'pip', 'download', '--no-input', '--disable-pip-version-check',
        '--only-binary=:all:', '--python-version', '311', '--implementation', 'cp', '--abi', 'cp311', '--abi', 'abi3',
        '--index-url', 'https://pypi.org/simple', '--find-links', str(wheels), '--dest', str(wheels),
        '--timeout', '60', '--retries', '1', '--trusted-host', 'pypi.org', '--trusted-host', 'files.pythonhosted.org']
    for platform in ['manylinux_2_' + str(n) + '_aarch64' for n in range(34, 16, -1)] + ['manylinux2014_aarch64', 'linux_aarch64']:
        base += ['--platform', platform]
    specs = list(specifications)
    for attempt in range(4):
        remaining = min(240, deadline - time.monotonic())
        assert remaining > 0, 'cache_extension_deadline_reached'
        try:
            p = subprocess.run(base + specs, capture_output=True, timeout=remaining)
        except subprocess.TimeoutExpired as exc:
            (Path(log_dir) / ('pip-' + str(attempt) + '.log')).write_bytes((exc.stdout or b'') + (exc.stderr or b''))
            raise
        (Path(log_dir) / ('pip-' + str(attempt) + '.log')).write_bytes(p.stdout + p.stderr)
        assert p.returncode == 0, 'cache_extension_download_failed_read_saved_log'
        metadata = metadata_for(wheels)
        missing = set()
        for parsed in metadata.values():
            for text in parsed.get_all('Requires-Dist', []):
                requirement = Requirement(text)
                if requirement.marker and not requirement.marker.evaluate(target):
                    continue
                assert not requirement.url, 'unexpected_direct_dependency_url'
                name = canonicalize_name(requirement.name)
                if name not in metadata or Version(metadata[name]['Version']) not in requirement.specifier:
                    missing.add(requirement.name + str(requirement.specifier))
        if not missing:
            for text in specifications:
                requirement = Requirement(text)
                name = canonicalize_name(requirement.name)
                assert name in metadata and Version(metadata[name]['Version']) in requirement.specifier
            return metadata
        specs += sorted(missing)
    raise AssertionError('target_linux_dependency_closure_incomplete')
