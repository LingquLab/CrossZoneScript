"""复用宿主已下载CPU Torch，在PC准备Linux依赖缓存并核验目标marker闭包。"""
import argparse
from datetime import datetime, timezone
from email.parser import Parser
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
import uuid
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'megamoe_pr22'))
from common import connect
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


def main():
    parser = argparse.ArgumentParser(description='PC准备宿主Linux/aarch64/Python3.11依赖，不安装系统包或运行设备测试')
    parser.add_argument('--args-file', type=Path, required=True, help='当前必须为空JSON对象，复用路径从已保存失败回执取得')
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')) == {}
    receipts = Path.cwd() / 'run/pr3-host-dependencies-20261209'
    previous = json.loads((receipts / 'result.json').read_text(encoding='utf-8'))['dependency_cache']
    assert previous['status'] == 'failed' and previous['phase'] == 'resolve_host_dependency_wheels'
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
    root = Path('D:/cross_zone/DeepGEMM-Ascend/deployments') / ('pr3-host-dependency-cache-' + run_id)
    root.mkdir(exist_ok=False)
    wheels = root / 'wheelhouse'
    wheels.mkdir()
    (receipts / 'pc-cache-request.json').write_text(json.dumps(dict(root=str(root), previous=previous['root'])), encoding='utf-8')
    report = dict(action='prepare_pc_host_dependency_cache', root=str(root), phase='retrieve_completed_cpu_wheel', npu_tests_run=False)
    deadline = time.monotonic() + 650
    client = None
    try:
        client = connect('141.61.94.143')
        client.get_transport().set_keepalive(15)
        torch_name = 'torch-2.10.0+cpu-cp311-cp311-manylinux_2_28_aarch64.whl'
        remote_torch = previous['root'] + '/wheelhouse/' + torch_name
        _, stdout, stderr = client.exec_command('sha256sum ' + shlex.quote(remote_torch), timeout=30)
        digest = stdout.read().decode().split()[0]
        assert stdout.channel.recv_exit_status() == 0 and len(digest) == 64
        helper = Path(__file__).with_name('export_headers_host.py').read_text(encoding='utf-8')
        source = 'DIRECTORY=' + repr(previous['root'] + '/headers-' + run_id) + '\n' + helper
        _, stdout, stderr = client.exec_command('timeout -k 5s 45s python3 -B -c ' + shlex.quote(source), timeout=55)
        out, err = stdout.read(), stderr.read()
        (root / 'headers-export.stdout.log').write_bytes(out)
        (root / 'headers-export.stderr.log').write_bytes(err)
        assert stdout.channel.recv_exit_status() == 0, 'host_header_export_failed'
        headers = json.loads(out)
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(90)
            sftp.get(remote_torch, str(wheels / torch_name))
            sftp.get(headers['path'], str(root / 'host-development-headers.tar.gz'))
        assert hashlib.sha256((wheels / torch_name).read_bytes()).hexdigest() == digest, 'cpu_torch_transfer_hash_mismatch'
        assert hashlib.sha256((root / 'host-development-headers.tar.gz').read_bytes()).hexdigest() == headers['sha256']
        report['reused_torch_sha256'] = digest
        report['headers'] = headers
        client.close()
        client = None
        report['phase'] = 'download_remaining_host_wheels'
        specs = ['torch==2.10.0+cpu', 'torch-npu==2.10.0.post7', 'tilelang==0.1.16', 'numpy==1.26.4',
                 'pybind11==3.1.0', 'setuptools==80.10.2', 'wheel==0.48.0', 'ninja==1.13.2',
                 'tree-sitter==0.27.0', 'tree-sitter-cpp==0.23.4', 'pip==25.3']
        target = default_environment()
        target.update(os_name='posix', sys_platform='linux', platform_system='Linux', platform_machine='aarch64',
            python_version='3.11', python_full_version='3.11.6', implementation_name='cpython',
            implementation_version='3.11.6', platform_python_implementation='CPython', extra='')
        base = [sys.executable, '-m', 'pip', 'download', '--disable-pip-version-check', '--no-input',
                '--only-binary=:all:', '--python-version', '311', '--implementation', 'cp',
                '--abi', 'cp311', '--abi', 'abi3', '--index-url', 'https://pypi.org/simple',
                '--find-links', str(wheels), '--dest', str(wheels), '--timeout', '60', '--retries', '1',
                '--trusted-host', 'pypi.org', '--trusted-host', 'files.pythonhosted.org']
        for platform in ['manylinux_2_' + str(n) + '_aarch64' for n in range(34, 16, -1)] + ['manylinux2014_aarch64', 'linux_aarch64']:
            base += ['--platform', platform]
        for attempt in range(4):
            seconds = min(240, deadline - time.monotonic())
            assert seconds > 0, 'pc_download_deadline_reached'
            p = subprocess.run(base + specs, capture_output=True, timeout=seconds)
            (root / ('pip-download-' + str(attempt) + '.log')).write_bytes(p.stdout + p.stderr)
            assert p.returncode == 0, 'pc_wheel_download_failed_read_saved_log'
            metadata = {}
            for file in wheels.glob('*.whl'):
                with zipfile.ZipFile(file) as wheel:
                    member = next(name for name in wheel.namelist() if name.endswith('.dist-info/METADATA'))
                    parsed = Parser().parsestr(wheel.read(member).decode('utf-8'))
                name = canonicalize_name(parsed['Name'])
                assert name not in metadata, 'multiple_versions_in_wheel_cache'
                metadata[name] = parsed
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
                break
            specs += sorted(missing)
        else:
            raise AssertionError('linux_dependency_closure_incomplete')
        tilelang = next(wheels.glob('tilelang-0.1.16-*.whl'))
        with zipfile.ZipFile(tilelang) as wheel:
            assert 'tilelang/ascend/__init__.py' in wheel.namelist()
        files = sorted(wheels.glob('*.whl')) + [root / 'host-development-headers.tar.gz']
        artifacts = [dict(path=str(file), name=file.name, size=file.stat().st_size,
                          sha256=hashlib.sha256(file.read_bytes()).hexdigest()) for file in files]
        report.update(status='passed', phase='pc_host_dependency_cache_ready', artifacts=artifacts,
                      linux_dependency_closure_verified=True, tilelang_ascend_namespace_present=True,
                      package_versions={name: parsed['Version'] for name, parsed in metadata.items()})
    except Exception as exc:
        report.update(status='failed', error_type=type(exc).__name__,
                      reason=str(exc) if isinstance(exc, AssertionError) else 'inspect_pc_task_cache_logs')
    finally:
        if client is not None:
            client.close()
    report['saved_report'] = str(root / 'result.json')
    (root / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    (receipts / 'pc-cache-result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
