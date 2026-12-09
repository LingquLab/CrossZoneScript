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
        self.inventory=None
        if args.get('inventory_file'):
            self.inventory=json.loads(Path(args['inventory_file']).read_text())['nodes']
            assert len(self.inventory)==8 and [row['node'] for row in self.inventory]==list(range(8))
            self.hosts=[row['host'] for row in self.inventory]
            assert len(set(self.hosts))==8 and self.hosts[0]==args['host']
            for row in self.inventory:
                ipaddress.ip_address(row['host']);assert isinstance(row['port'],int) and 0<row['port']<65536
                assert __import__('re').fullmatch('[A-Za-z_][A-Za-z0-9_.-]{0,63}',row['user'])
        else:
            _, _, _, allowed = read_credentials(args['credential_file'], args['host'])
            assert len(allowed) == 8
            self.hosts = [args['host']] + sorted(allowed - {args['host']}, key=ipaddress.ip_address)
        self.ssh = find_ssh()
        self.known = Path(args['known_hosts_file']) if args.get('known_hosts_file') else Path.home()/'.ssh/known_hosts'
        assert self.known.is_file()

    def call(self, node, source, timeout=60, label='query'):
        host = self.hosts[node]
        if self.inventory:
            user,port=self.inventory[node]['user'],self.inventory[node]['port']
        else:
            user, _, port, allowed = read_credentials(self.args['credential_file'], host)
            assert host in allowed
        with tempfile.TemporaryDirectory(prefix='ssh-', dir=self.work) as temp:
            helper = Path(temp) / 'askpass.sh'
            helper.write_text('#!/bin/sh\nexec "$MEGAMOE_PYTHON" "$MEGAMOE_ASKPASS_READER" --askpass "$@"\n', newline='\n')
            helper.chmod(0o700)
            env = dict(os.environ, SSH_ASKPASS=helper.as_posix(), SSH_ASKPASS_REQUIRE='force', DISPLAY='unused:0',
                       MEGAMOE_PYTHON=Path(sys.executable).as_posix(),
                       MEGAMOE_ASKPASS_READER=Path(__file__).with_name('native_ssh_probe.py').as_posix(),
                       MEGAMOE_CREDENTIAL_FILE=self.args.get('credential_file',''), MEGAMOE_TARGET_HOST=host)
            if self.inventory:
                options=['-o','PreferredAuthentications=publickey','-o','PasswordAuthentication=no','-o','KbdInteractiveAuthentication=no','-o','PubkeyAuthentication=yes']
                if self.args.get('identity_file'):
                    assert Path(self.args['identity_file']).is_file(),'CLUSTER_IDENTITY_MISSING'
                    options+=['-o','IdentitiesOnly=yes','-i',self.args['identity_file']]
                env=dict(os.environ)
            else:options=auth_options(self.args,host,user,port)
            command = [str(self.ssh), '-T', '-o', 'BatchMode=yes' if self.inventory else 'BatchMode=no', '-o', 'StrictHostKeyChecking=yes',
                       '-o', 'UserKnownHostsFile=' + self.known.as_posix(), '-o', 'ConnectTimeout=10',
                       '-o', 'ConnectionAttempts=1', '-o', 'NumberOfPasswordPrompts=1',
                       *options,
                       '-p', str(port), user + '@' + host, 'python3 -']
            for attempt in range(2):
                try:
                    result = subprocess.run(command, input=source.encode(), capture_output=True, env=env, timeout=timeout)
                except subprocess.TimeoutExpired:
                    return dict(node=node, host=host, status='UNKNOWN', reason='SSH_TIMEOUT')
                # 已观察到节点偶发拒绝同一组凭据；仅在认证失败、远端尚未执行时再连接一次。
                auth_failed = result.returncode == 255 and not result.stdout and classify_error(result.stderr.decode('utf-8','replace')) == 'AUTHENTICATION_FAILED'
                if attempt == 0 and auth_failed and not self.inventory:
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

    def copy_to(self,node,source,destination):
        assert self.inventory,'COPY_REQUIRES_KEY_ONLY_INVENTORY'
        row=self.inventory[node];scp=self.ssh.with_name('scp')
        command=[str(scp),'-q','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
                 '-o','UserKnownHostsFile='+str(self.known),'-o','ConnectTimeout=10','-o','PreferredAuthentications=publickey',
                 '-o','PasswordAuthentication=no','-o','KbdInteractiveAuthentication=no','-o','PubkeyAuthentication=yes']
        if self.args.get('identity_file'):command+=['-o','IdentitiesOnly=yes','-i',self.args['identity_file']]
        result=subprocess.run(command+['-P',str(row['port']),str(source),row['user']+'@'+row['host']+':'+str(destination)],capture_output=True,timeout=180)
        assert result.returncode==0,'SCP_FAILED_NODE_'+str(node)

    def download_file(self,node,source,destination,timeout=180):
        """使用已验证key把文件写到调用机器，二进制不进入返回消息或日志。"""
        host=self.hosts[node];source=str(source);destination=Path(destination)
        assert __import__('re').fullmatch(r'/opt/tilexr-comm-nightly-86d5/exports/[A-Za-z0-9_./-]+',source) and '..' not in Path(source).parts
        if self.inventory:
            row=self.inventory[node];user,port=row['user'],row['port']
            options=['-o','PreferredAuthentications=publickey']
            if self.args.get('identity_file'):options+=['-o','IdentitiesOnly=yes','-i',str(self.args['identity_file'])]
        else:
            user,_,port,allowed=read_credentials(self.args['credential_file'],host);assert host in allowed
            options=auth_options(dict(self.args,ssh_auth='key'),host,user,port)
        command=[str(self.ssh),'-T','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
                 '-o','UserKnownHostsFile='+self.known.as_posix(),'-o','ConnectTimeout=10','-o','ConnectionAttempts=1',
                 '-o','PasswordAuthentication=no','-o','KbdInteractiveAuthentication=no',*options,'-p',str(port),user+'@'+host,'python3 -']
        code='import pathlib,shutil,sys\nwith pathlib.Path('+repr(source)+').open("rb") as stream:shutil.copyfileobj(stream,sys.stdout.buffer,1024*1024)\n'
        destination.parent.mkdir(parents=True,exist_ok=True);partial=destination.with_suffix(destination.suffix+'.part')
        with partial.open('wb') as output:
            result=subprocess.run(command,input=code.encode(),stdout=output,stderr=subprocess.PIPE,timeout=timeout)
        assert result.returncode==0,'DOWNLOAD_FAILED_NODE_'+str(node)
        partial.replace(destination)
        return destination.stat().st_size
