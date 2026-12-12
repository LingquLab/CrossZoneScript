"""使用绿区本会话已有凭据直连授权服务器，并收尾本次拥有的SSH进程。"""
import ast
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import tempfile

PORTS = {'7.248.102.' + str(i): 2222 if i == 53 else 22
         for i in (53, 54, 55, 56, 57, 65, 66, 67, 68)}


class DirectSSH:
    def __init__(self, output, helper_source):
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.helper_source = helper_source

    def __enter__(self):
        saved = Path.cwd()/'runs/greenpc-proxyjump-without-batchmode-20261212/1/execution/script.py'
        tree = ast.parse(saved.read_text(encoding='utf-8'))
        self.secret = next(node.value.value for node in tree.body
                           if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                           and isinstance(node.value.value, str)
                           and any(isinstance(target, ast.Name) and target.id == 'secret'
                                   for target in node.targets))
        self.temporary = tempfile.TemporaryDirectory(prefix='pr3-direct-ssh-')
        self.local = Path(self.temporary.name)
        cs = self.local/'AskPass.cs'
        self.helper = self.local/'AskPass.exe'
        cs.write_text(self.helper_source, encoding='utf-8')
        command = "Add-Type -Path '"+str(cs).replace("'","''")+"' -OutputAssembly '"+str(self.helper).replace("'","''")+"' -OutputType ConsoleApplication -ErrorAction Stop"
        with (self.output/'helper.log').open('wb') as log:
            subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],
                           stdin=subprocess.DEVNULL,stdout=log,stderr=log,check=True,timeout=25,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        return self

    def __exit__(self, *unused):
        self.secret = None
        self.temporary.cleanup()

    def run(self, host, script, label, timeout=35):
        if host not in PORTS:
            raise ValueError('host outside deployment inventory')
        port = PORTS[host]
        try:
            with socket.create_connection((host,port),timeout=4):
                pass
        except OSError as error:
            return dict(host=host,port=port,stage='tcp',status='unverified',
                        reason=type(error).__name__)
        prompts = self.local/label
        prompts.mkdir()
        env = os.environ.copy()
        env.update(SSH_ASKPASS=str(self.helper),SSH_ASKPASS_REQUIRE='force',DISPLAY='pr3-direct',
                   TASK_SSH_LOGIN_PASSWORD=self.secret,TASK_SSH_PROMPTS=str(prompts),
                   TASK_SSH_ALLOWED_HOSTS=','.join(PORTS))
        executable = Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
        argv = [str(executable),'-F','none','-o','ProxyCommand=none','-o','ProxyJump=none',
                '-o','ControlPath=none','-o','ControlMaster=no','-o','BatchMode=no',
                '-o','NumberOfPasswordPrompts=1','-o','StrictHostKeyChecking=accept-new',
                '-o','UpdateHostKeys=no','-o','ConnectTimeout=6','-o','ConnectionAttempts=1',
                '-o','ServerAliveInterval=8','-o','ServerAliveCountMax=1',
                '-p',str(port),'root@'+host,shlex.join(['python3','-'])]
        out = self.output/(label+'.stdout')
        err = self.output/(label+'.stderr')
        with out.open('wb') as stdout, err.open('wb') as stderr:
            child = subprocess.Popen(argv,env=env,stdin=subprocess.PIPE,stdout=stdout,stderr=stderr,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                child.communicate(input=script.encode(),timeout=timeout)
            except subprocess.TimeoutExpired:
                subprocess.run(['taskkill.exe','/PID',str(child.pid),'/T','/F'],
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=6,
                               creationflags=subprocess.CREATE_NO_WINDOW)
                child.wait(timeout=4)
                return dict(host=host,port=port,stage='ssh',status='unverified',reason='timeout')
        if child.returncode:
            try:
                failure = json.loads(out.read_text(encoding='utf-8').splitlines()[-1])
            except (ValueError, IndexError):
                failure = {}
            if isinstance(failure, dict) and failure.get('error'):
                return dict(host=host,port=port,stage='remote',status='unverified',
                            reason=str(failure['error'])[-1800:].replace(self.secret,'[REDACTED]'))
            message = err.read_text(encoding='utf-8',errors='replace').lower()
            reason = next((value for value in ('permission denied','host key verification failed',
                           'remote host identification has changed','connection refused',
                           'connection timed out','no route to host','assertionerror',
                           'filenotfounderror') if value in message),'command failed; inspect saved log')
            return dict(host=host,port=port,stage='ssh',status='unverified',reason=reason)
        try:
            data = json.loads(out.read_text(encoding='utf-8').splitlines()[-1])
        except (ValueError,IndexError):
            return dict(host=host,port=port,stage='output',status='unverified',reason='invalid structured output')
        if data.get('host',host) != host:
            raise RuntimeError('remote reply has an unexpected host')
        data['host']=host
        data['ssh_port']=port
        data.setdefault('port',port)
        data.setdefault('status','queried')
        return data

    def upload(self, host, source, target, label, timeout=180):
        if host not in PORTS:
            raise ValueError('host outside deployment inventory')
        source=Path(source)
        prompts=self.local/label
        prompts.mkdir()
        env=os.environ.copy()
        env.update(SSH_ASKPASS=str(self.helper),SSH_ASKPASS_REQUIRE='force',DISPLAY='pr3-direct',
                   TASK_SSH_LOGIN_PASSWORD=self.secret,TASK_SSH_PROMPTS=str(prompts),
                   TASK_SSH_ALLOWED_HOSTS=','.join(PORTS))
        executable=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/scp.exe'
        argv=[str(executable),'-F','none','-o','ProxyCommand=none','-o','ProxyJump=none',
              '-o','ControlPath=none','-o','ControlMaster=no','-o','BatchMode=no',
              '-o','NumberOfPasswordPrompts=1','-o','StrictHostKeyChecking=accept-new',
              '-o','UpdateHostKeys=no','-o','ConnectTimeout=6',
              '-o','ServerAliveInterval=8','-o','ServerAliveCountMax=1',
              '-P',str(PORTS[host]),source.name,'root@'+host+':'+target]
        with (self.output/(label+'.log')).open('wb') as log:
            child=subprocess.Popen(argv,cwd=str(source.parent),env=env,stdin=subprocess.DEVNULL,
                                   stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                result=child.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                subprocess.run(['taskkill.exe','/PID',str(child.pid),'/T','/F'],
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=6,
                               creationflags=subprocess.CREATE_NO_WINDOW)
                child.wait(timeout=4)
                raise RuntimeError('SCP timeout; inspect partial file before retry')
        if result:
            raise RuntimeError('SCP failed; inspect the saved transfer log')
