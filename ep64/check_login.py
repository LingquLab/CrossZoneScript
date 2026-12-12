"""只读验证本会话既有跳板机与EP64登录路径，凭据仅在绿区本地读取。"""
import concurrent.futures
import datetime
import json
import subprocess
from preflight import Gateway, HOSTS

with Gateway() as gateway:
    jump = subprocess.run([gateway.ssh, '-T', '-p', '8120', '-o', 'PreferredAuthentications=password', '-o', 'PubkeyAuthentication=no', '-o', 'NumberOfPasswordPrompts=1', '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=accept-new', 'root@7.221.134.132', 'hostname'], env=gateway.environment, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    report = {'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(), 'bridge':'EXEC_RECEIVED', 'jump_login':jump.returncode == 0}
    if jump.returncode == 0:
        def check(host):
            try:
                result = gateway.run(host, 'hostname', timeout=25)
                return {'host':host, 'login':'PASS' if result.returncode == 0 and result.stdout.strip() else 'FAIL'}
            except (OSError, subprocess.SubprocessError):
                return {'host':host, 'login':'UNKNOWN'}
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            report['targets'] = list(pool.map(check, HOSTS))
    print(json.dumps(report))
    if not report['jump_login'] or any(r['login'] != 'PASS' for r in report.get('targets', [])):
        raise SystemExit(1)
