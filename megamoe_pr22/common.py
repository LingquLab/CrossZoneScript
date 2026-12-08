"""当前会话的八机绿区操作共用代码；私钥始终留在绿区 PC。"""
import argparse
import datetime
import json
import logging
from pathlib import Path
import shlex

import paramiko

HOSTS = ['141.61.94.' + str(n) for n in (99, 103, 107, 111, 139, 143, 147, 151)]
CONTAINER = 'deepep_test_zzy'
ROOT = '/home/c00996840/ai/DeepGEMM-Ascend-public'
REVISION = '184bb5a6e97669dfd5ad702a49f355cf7888bfbb'
BRANCH = 'codex/megamoe-tilexr-recordmarker'
URL = 'https://github.com/chaowick/DeepGEMM-Ascend-public.git'
PINS = dict(zip(HOSTS, [
    '9uxavxVxkWl94y6z/mTDuuCVpFE+Ze3QuylWcri4IOk',
    'EpAjKnq2nXtlKEd3j0r5VI/zpnecdNMEpdkp186MrFs',
    'CR9n9likN1p/n5EfkuDlkDVcBLZ7ek6gIa1AG4ZwZsg',
    'R31+RvMcbB6/wl37Aw2j9R7VpjQ8JkaXtFcRKVBe9cE',
    'iIHfFRu2mDJCfEYmxCJzKp8yzO8RSMlC+ib0HloaNo0',
    'uDZOF2hAxnVKmIKbR39MWE3LOt+K1SdkJDWhupBpHq8',
    '6UthuIgE1svpp3r6u8lhy9bOQmqjfbNhzDi9NThuuxQ',
    'QeF4IxDt9YOTW8jrK/HbH+1Jw+ELJWUEVPX04vXO5do',
]))


class PinPolicy(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        import base64
        import hashlib
        actual = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')
        if actual != PINS[hostname]:
            raise paramiko.SSHException('server_fingerprint_changed')
        client.get_host_keys().add(hostname, key.get_name(), key)


def options():
    parser = argparse.ArgumentParser(description='PR22 八机部署/验证；无隐式测试开关')
    parser.add_argument('--args-file', type=Path, help='Bridge 显式参数 JSON 文件')
    args = parser.parse_args()
    return json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}


def folder(phase):
    result = Path.cwd() / 'run' / 'pr22' / (phase + '-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    result.mkdir(parents=True, exist_ok=False)
    return result


def connect(host):
    logging.disable(logging.CRITICAL)
    key = paramiko.RSAKey.from_private_key_file(str(Path.home() / '.ssh' / 'npass_id_rsa'))
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(PinPolicy())
    client.connect(hostname=host, username='root', pkey=key, allow_agent=False,
                   look_for_keys=False, timeout=10, auth_timeout=10, banner_timeout=10)
    return client


def remote(host, source, log_dir, timeout=120):
    client = None
    try:
        client = connect(host)
        stdin, stdout, stderr = client.exec_command(
            'timeout -k 10s ' + str(timeout) + 's python3 -B -', timeout=timeout + 15)
        stdin.write(source)
        stdin.flush()
        stdin.channel.shutdown_write()
        out = stdout.read()
        err = stderr.read()
        code = stdout.channel.recv_exit_status()
        (log_dir / (host + '.stdout.log')).write_bytes(out)
        (log_dir / (host + '.stderr.log')).write_bytes(err)
        row = json.loads(out)
        row.update(host=host, remote_exit_code=code)
        if code:
            row['status'] = 'failed'
        return row
    except Exception as exc:
        return dict(host=host, status='failed', error_type=type(exc).__name__)
    finally:
        if client is not None:
            client.close()
