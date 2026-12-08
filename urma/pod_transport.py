"""复用文档中的同组节点凭据，执行有界 SSH 操作；凭据只进入 askpass 私有管道。"""
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from native_ssh_probe import find_ssh, read_credentials, classify_error
from pod_ssh_auth import auth_options


class PodTransport:
    def __init__(self, args, work):
        self.args = args
        self.work = Path(work)
        self.work.mkdir(exist_ok=True)
        _, _, _, allowed = read_credentials(args['credential_file'], args['host'])
        assert len(allowed) == 8
        self.hosts = [args['host']] + sorted(allowed - {args['host']}, key=ipaddress.ip_address)
        self.ssh = find_ssh()
        self.known = Path.home() / '.ssh/known_hosts'
        assert self.known.is_file()

    def call(self, node, source, timeout=60, label='query'):
        host = self.hosts[node]
        user, _, port, allowed = read_credentials(self.args['credential_file'], host)
        assert host in allowed
        with tempfile.TemporaryDirectory(prefix='ssh-', dir=self.work) as temp:
            helper = Path(temp) / 'askpass.sh'
            helper.write_text('#!/bin/sh\nexec "$MEGAMOE_PYTHON" "$MEGAMOE_ASKPASS_READER" --askpass "$@"\n', newline='\n')
            helper.chmod(0o700)
            env = dict(os.environ, SSH_ASKPASS=helper.as_posix(), SSH_ASKPASS_REQUIRE='force', DISPLAY='unused:0',
                       MEGAMOE_PYTHON=Path(sys.executable).as_posix(),
                       MEGAMOE_ASKPASS_READER=Path(__file__).with_name('native_ssh_probe.py').as_posix(),
                       MEGAMOE_CREDENTIAL_FILE=self.args['credential_file'], MEGAMOE_TARGET_HOST=host)
            command = [str(self.ssh), '-T', '-o', 'BatchMode=no', '-o', 'StrictHostKeyChecking=yes',
                       '-o', 'UserKnownHostsFile=' + self.known.as_posix(), '-o', 'ConnectTimeout=10',
                       '-o', 'ConnectionAttempts=1', '-o', 'NumberOfPasswordPrompts=1',
                       *auth_options(self.args,host,user,port),
                       '-p', str(port), user + '@' + host, 'python3 -']
            for attempt in range(2):
                try:
                    result = subprocess.run(command, input=source.encode(), capture_output=True, env=env, timeout=timeout)
                except subprocess.TimeoutExpired:
                    return dict(node=node, host=host, status='UNKNOWN', reason='SSH_TIMEOUT')
                # 已观察到节点偶发拒绝同一组凭据；仅在认证失败、远端尚未执行时再连接一次。
                auth_failed = result.returncode == 255 and not result.stdout and classify_error(result.stderr.decode('utf-8','replace')) == 'AUTHENTICATION_FAILED'
                if attempt == 0 and auth_failed:
                    (self.work / (str(node) + '-' + label + '-auth-attempt1.log')).write_bytes(result.stderr)
                    time.sleep(5)
                    continue
                break
            (self.work / (str(node) + '-' + label + '.log')).write_bytes(result.stdout + result.stderr)
            try:
                data = json.loads(result.stdout)
                assert isinstance(data, dict)
                assert 'node' not in data or data['node'] == node
                return dict(data, node=node, host=host, transport_exit=result.returncode)
            except (ValueError, AssertionError):
                reason = classify_error(result.stderr.decode('utf-8', 'replace')) if result.returncode else 'RESPONSE_NOT_JSON'
                return dict(node=node, host=host, status='UNKNOWN', reason=reason)
