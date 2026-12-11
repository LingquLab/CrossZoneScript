"""只读检查绿区 PC 的 ma 别名、SSH 客户端及已配置端口；不扫描其他端口，不修改配置。"""
import argparse
import concurrent.futures
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess


def check(host):
    try:
        resolved = subprocess.run(['ssh', '-G', host], capture_output=True, text=True, timeout=8)
        fields = {}
        for line in resolved.stdout.splitlines():
            parts = line.split(None, 1)
            if len(parts) == 2 and parts[0] in ('hostname', 'port', 'user'):
                fields[parts[0]] = parts[1]
        result = {'alias': host, 'ssh_config_exit': resolved.returncode, 'resolved': fields}
        if resolved.returncode or not fields.get('hostname') or not fields.get('port'):
            result['status'] = 'configuration_unavailable'
            return result
        try:
            with socket.create_connection((fields['hostname'], int(fields['port'])), timeout=5) as conn:
                conn.settimeout(4)
                banner = conn.recv(256).decode('ascii', 'replace').splitlines()
                result['tcp_status'] = 'connected'
                result['ssh_banner'] = banner[0][:180] if banner and banner[0].startswith('SSH-') else 'not_observed'
        except OSError as e:
            result['tcp_status'] = type(e).__name__
        return result
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return {'alias': host, 'error': type(e).__name__}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件；无额外参数')
    parser.parse_args()
    config_files = []
    paths = {Path.home() / '.ssh/config'}
    if os.getenv('USERPROFILE'):
        paths.add(Path(os.environ['USERPROFILE']) / '.ssh/config')
    if os.getenv('HOME'):
        paths.add(Path(os.environ['HOME']) / '.ssh/config')
    for path in sorted(paths):
        config_files.append({'path': str(path), 'exists': path.is_file(),
                             'modified_utc': datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat() if path.is_file() else None})
    package = Path('D:/cross_zone/ArcVexa-staging/1003a6212d0445e991863caf7984d6c02bb4f974/ArcVexa-source.tar.gz')
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        hosts = list(pool.map(check, ('ma-0', 'ma-1', 'ma-2')))
    print(json.dumps({'read_only': True, 'workloads_launched': False, 'configuration_modified': False,
                      'checked_at_utc': datetime.now(timezone.utc).isoformat(), 'ssh_executable': shutil.which('ssh'),
                      'config_files': config_files, 'archive_exists': package.is_file(),
                      'archive_sha256': hashlib.sha256(package.read_bytes()).hexdigest() if package.is_file() else None,
                      'hosts': hosts}))


if __name__ == '__main__':
    main()
