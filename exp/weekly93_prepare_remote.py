"""在 180 下载用户指定同批次安装包，检查主机、安装器帮助和包内自检。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import ssl
import subprocess
import time
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

ROOT = Path('/home/c00996840/ai/exp')
PKG = Path('/home/c00996840/pkg')
DOWNLOADS = PKG / 'installers/cann-9.3.0-weekly.20261202.01'
SOURCE = 'https://ascend.devcloud.huaweicloud.com/artifactory/cann-run-mirror/software/master/20261202000325593/'
NAMES = ('Ascend-cann-toolkit_9.3.0~weekly.20261202.01_linux-aarch64.run',
         'Ascend-cann-950-ops_9.3.0~weekly.20261202.01_linux-aarch64.run')
PROXY = 'http://141.1.209.5:9999'
MAX_PACKAGE_BYTES = 16 * 1024 ** 3
RESUME_OPS = globals().get('RESUME_OPS', False)


def sha256(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(8388608), b''):
            value.update(chunk)
    return value.hexdigest()


def main():
    receipt = ROOT / 'run/scripts/weekly93-prepare-result.json'
    prior = None
    if RESUME_OPS:
        prior = json.loads(receipt.read_text())
        assert prior['status'] == 'failed' and prior['failed_stage'] == 'download_950_ops'
        assert prior['reason'] == 'package_download_deadline_reached' and prior['installation_started'] is False
        assert len(prior['packages']) == 1 and prior['packages'][0]['name'] == NAMES[0]
        assert prior['packages'][0]['help_exit_code'] == 0
    else:
        assert not receipt.exists(), 'prior_weekly93_prepare_requires_inspection'
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    folder = ROOT / 'run/scripts' / ('weekly93-prepare-' + stamp)
    folder.mkdir()
    report = dict(status='failed', phase='weekly93_download_and_installer_inspection', host='141.61.54.180',
        download_directory=str(DOWNLOADS), requested_install_parent=str(PKG), packages=[],
        installation_started=False, npu_tests_run=False, driver_changed=False, profiles_changed=False,
        download_tls='request_local_skip_verification', proxy_used=True, log_dir=str(folder))
    if RESUME_OPS:
        (folder / 'previous-attempt.json').write_bytes(receipt.read_bytes())
        report.update(resumed_from=prior['log_dir'], packages=prior['packages'])
    stage = 'host_inventory'
    def checkpoint():
        receipt.write_text(json.dumps(report, indent=2))
    def command(argv, name, timeout):
        with (folder / (name + '.log')).open('xb') as log:
            process = subprocess.Popen(argv, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
            try:
                code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    report['forced_kill'] = True
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=10)
                raise
        return code, folder / (name + '.log')
    try:
        assert os.geteuid() == 0 and os.uname().machine == 'aarch64', 'unexpected_host_identity_or_architecture'
        report['architecture'] = os.uname().machine
        os_info = {}
        for line in Path('/etc/os-release').read_text().splitlines():
            if '=' in line:
                key, value = line.split('=', 1)
                if key in ('ID', 'VERSION_ID', 'PRETTY_NAME'):
                    os_info[key] = value.strip('"')
        report['os'] = os_info
        driver = Path('/usr/local/Ascend/driver/version.info')
        report['driver_version'] = [line.strip()[:200] for line in driver.read_text().splitlines()
            if re.match(r'(?i)^(Version|Innerversion|compatible_version|package_version)=', line)][:6]
        code, npu_log = command(['npu-smi', 'info'], 'npu-info', 30)
        report['npu_smi_exit_code'] = code
        assert code == 0, 'npu_inventory_query_failed'
        report['npu_info_excerpt'] = [line[:220] for line in npu_log.read_text(errors='replace').splitlines()
            if re.search(r'Name|950|Driver|Firmware|NPU-SMI', line)][:8]
        assert not PKG.is_symlink() and not DOWNLOADS.is_symlink(), 'package_directory_is_symlink'
        PKG.mkdir(exist_ok=True)
        report['free_bytes_before'] = shutil.disk_usage(PKG).free
        assert report['free_bytes_before'] >= 20 * 1024 ** 3, 'insufficient_space_for_package_preparation'
        DOWNLOADS.mkdir(parents=True, exist_ok=True)
        if RESUME_OPS:
            assert {p.name for p in DOWNLOADS.iterdir()} == {NAMES[0], NAMES[1] + '.part'}, 'unexpected_resume_download_files'
            toolkit = DOWNLOADS / NAMES[0]
            assert not toolkit.is_symlink() and toolkit.stat().st_size == prior['packages'][0]['bytes']
            assert sha256(toolkit) == prior['packages'][0]['sha256'] == '08745c81b86eef41e73265127454fbc3e71bfb666cbc1aae70f0cbf5146eaf93'
        else:
            assert not list(DOWNLOADS.iterdir()), 'existing_downloads_require_inspection'
        checkpoint()
        opener = build_opener(ProxyHandler({'http': PROXY, 'https': PROXY}),
                              HTTPSHandler(context=ssl._create_unverified_context()))
        for index, name in enumerate(NAMES):
            if RESUME_OPS and index == 0:
                continue
            stage = 'download_' + ('toolkit' if index == 0 else '950_ops')
            destination = DOWNLOADS / name
            partial = DOWNLOADS / (name + '.part')
            progress = folder / (str(index) + '-download-progress.log')
            if RESUME_OPS:
                report['partial_bytes_before_resume'] = partial.stat().st_size
                checkpoint()
                report['download_resume'] = resume_package(partial, SOURCE + name, opener, progress,
                    max_bytes=MAX_PACKAGE_BYTES, timeout_seconds=2400)
                received = partial.stat().st_size
            else:
                received = download_fresh(opener, name, partial, progress, PKG)
            assert received >= 1048576, 'download_too_small_for_cann_package'
            with partial.open('rb') as stream:
                assert stream.read(64).startswith(b'#!'), 'download_is_not_shell_installer'
            partial.rename(destination)
            row = dict(name=name, source_url=SOURCE + name, path=str(destination), bytes=received, sha256=sha256(destination))
            report['packages'].append(row)
            checkpoint()
            stage = 'inspect_installer_help_' + str(index)
            code, help_log = command(['bash', str(destination), '--help'], str(index) + '-installer-help', 120)
            row['help_exit_code'] = code
            assert help_log.stat().st_size <= 1048576, 'installer_help_exceeds_budget'
            help_text = help_log.read_text(errors='replace')
            row['help_excerpt'] = [line[:300] for line in help_text.splitlines()
                if re.search(r'--install(?:\s|=|$)|--install-path|--quiet|--check|--info|--extract|--uninstall|--force|--full|--version|--noexec|--install-for-all|--install-username|--install-usergroup', line)][:24]
            assert code == 0 and '--install' in help_text and '--install-path' in help_text, 'installer_help_missing_required_path_controls'
            if re.search(r'(?m)^\s*--info(?:\s|,|$)', help_text):
                code, info_log = command(['bash', str(destination), '--info'], str(index) + '-installer-info', 90)
                row['info_exit_code'] = code
                row['installer_info'] = [line[:240] for line in info_log.read_text(errors='replace').splitlines()[:12]]
                assert code == 0, 'installer_info_query_failed'
            if re.search(r'(?m)^\s*--check(?:\s|,|$)', help_text):
                stage = 'installer_integrity_check_' + str(index)
                code, check_log = command(['bash', str(destination), '--check'], str(index) + '-installer-check', 240)
                row['integrity_check_exit_code'] = code
                row['integrity_excerpt'] = [line[:240] for line in check_log.read_text(errors='replace').splitlines()
                    if re.search(r'(?i)check|sha|md5|crc|integrity|pass|success|failed|error', line)][:8]
                assert code == 0, 'installer_integrity_check_failed'
            else:
                row['integrity_check_exit_code'] = None
            checkpoint()
        report.update(status='passed', free_bytes_after=shutil.disk_usage(PKG).free)
    except Exception as exc:
        import traceback
        with (folder / 'failure.log').open('w') as log:
            traceback.print_exc(file=log)
        report.update(status='failed', failed_stage=stage, error_type=type(exc).__name__,
            reason=str(exc)[:180] if isinstance(exc, AssertionError) else 'read_saved_weekly93_prepare_log')
        if isinstance(getattr(exc, 'code', None), int):
            report['http_status'] = exc.code
        partial = DOWNLOADS / (NAMES[1] + '.part')
        if partial.is_file() and not partial.is_symlink():
            report['partial_bytes_saved'] = partial.stat().st_size
    checkpoint()
    if report['status'] == 'passed':
        exported = report
    else:
        exported = {key:report[key] for key in ('status', 'phase', 'failed_stage', 'reason', 'error_type',
            'installation_started', 'npu_tests_run', 'download_directory', 'log_dir')}
        exported['completed_packages'] = [dict(name=p['name'], bytes=p['bytes'], sha256=p['sha256']) for p in report['packages']]
        if 'http_status' in report:
            exported['http_status'] = report['http_status']
        for key in ('partial_bytes_before_resume', 'partial_bytes_saved'):
            if key in report:
                exported[key] = report[key]
    print(json.dumps(exported))
    return 0 if report['status'] == 'passed' else 1


def download_fresh(opener, name, partial, progress, pkg):
    started, last_progress, received = time.monotonic(), 0, 0
    with opener.open(Request(SOURCE + name, headers={'User-Agent': 'wget/1.21'}), timeout=30) as response:
        assert response.status == 200, 'unexpected_download_status'
        length = int(response.headers.get('Content-Length', '0'))
        assert 0 <= length <= MAX_PACKAGE_BYTES, 'package_content_length_exceeds_budget'
        assert not length or shutil.disk_usage(pkg).free >= length + 10 * 1024 ** 3, 'insufficient_download_space'
        with partial.open('xb') as output, progress.open('x') as log:
            while True:
                assert time.monotonic() - started < 1200, 'package_download_deadline_reached'
                chunk = response.read(8388608)
                if not chunk:
                    break
                received += len(chunk)
                assert received <= MAX_PACKAGE_BYTES, 'package_download_size_budget_reached'
                output.write(chunk)
                if received - last_progress >= 67108864:
                    log.write(str(received) + '\n')
                    log.flush()
                    last_progress = received
        assert not length or received == length, 'incomplete_package_download'
    return received


if __name__ == '__main__':
    raise SystemExit(main())
