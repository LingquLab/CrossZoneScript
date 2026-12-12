"""Check the benchmark environment through the operator's documented two-hop SSH route."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile


def login_file():
    filename = 'EP64-机器登录说明.md'
    here = Path.cwd()
    roots = [here, here.parent.parent, Path('D:/project'), Path.home() / 'Documents',
             Path.home() / 'Downloads', Path.home() / 'Desktop']
    for root in roots:
        if not root.is_dir():
            continue
        for directory, children, files in os.walk(root):
            depth = len(Path(directory).relative_to(root).parts)
            children[:] = [c for c in children if depth < 4 and c not in
                           {'.git', '.state', 'node_modules', '.venv', 'runs', '__pycache__'}]
            for name in files:
                if name == filename or name.endswith('-' + filename):
                    return Path(directory) / name
    sys.exit('LOGIN_GUIDE_NOT_FOUND')


def jump_password(path):
    line = next((l for l in path.read_text(encoding='utf-8-sig').splitlines()
                 if l.startswith('|') and '跳板机' in l and '密码' in l), '')
    match = re.search(r'密码[^\x60|]*\x60([^\x60]+)\x60', line)
    if not match:
        sys.exit('LOGIN_GUIDE_FORMAT')
    return match.group(1)


def run_jump(args, command, *, input_file=None, timeout=150):
    git = shutil.which('git')
    git_ssh = Path(git).resolve().parent.parent / 'usr/bin/ssh.exe' if git else None
    ssh = str(git_ssh) if git_ssh and git_ssh.is_file() else shutil.which('ssh')
    if not ssh:
        sys.exit('SSH_MISSING')
    password = jump_password(login_file())
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        helper = root / 'prompt.py'
        helper.write_text("import os,sys\np=' '.join(sys.argv[1:]).lower()\n"
                          "if 'password' not in p or os.environ['EP_JUMP_HOST'] not in p: sys.exit(1)\n"
                          "print(os.environ['EP_JUMP_AUTH'])\n", encoding='ascii')
        if os.name == 'nt' and not (git_ssh and git_ssh.is_file()):
            ask = root / 'ask.cmd'
            ask.write_text('@echo off\n"' + sys.executable + '" "' + str(helper) + '" %*\n', encoding='utf-8')
        else:
            ask = root / 'ask.sh'
            ask.write_text('#!/bin/sh\nexec ' + shlex.join([Path(sys.executable).as_posix(), helper.as_posix()])
                           + ' "$@"\n', encoding='utf-8', newline='\n')
            ask.chmod(0o700)
        env = dict(os.environ, SSH_ASKPASS=ask.as_posix(), SSH_ASKPASS_REQUIRE='force',
                   DISPLAY='bridge', EP_JUMP_AUTH=password, EP_JUMP_HOST=args['jump'])
        cmd = [ssh, '-T', '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=8',
               '-o', 'PubkeyAuthentication=no', '-o', 'PreferredAuthentications=password',
               '-o', 'NumberOfPasswordPrompts=1', '-p', str(args['port']), 'root@' + args['jump'], command]
        result = subprocess.run(cmd, env=env, capture_output=True, stdin=input_file if input_file is not None else subprocess.DEVNULL, timeout=timeout)
    if result.returncode:
        err = result.stderr.decode(errors='replace').lower()
        hint = next((s for s in ['permission denied', 'connection timed out', 'host key verification failed',
                                 'connection refused', 'network is unreachable'] if s in err), 'remote command failed')
        sys.exit(f'SSH exit={result.returncode} ({hint})')
    return result.stdout.decode('utf-8', errors='replace')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    probe = """hostname; command -v npu-smi || true
if command -v docker >/dev/null; then docker ps --format '{{.Names}}' | head -20; fi
for f in /opt/deepgemm-ep64/etc/worker-env.sh /workspace/zzy/DeepGEMM-Ascend-public /usr/local/Ascend/ascend-toolkit/latest; do if test -e "$f"; then echo "$f"; fi; done
"""
    commands = []
    for i, host in enumerate(args['nodes']):
        inner = probe if i == 0 else 'hostname'
        cmd = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o',
               'StrictHostKeyChecking=accept-new', 'root@' + host, inner]
        commands.append('echo ' + shlex.quote(host) + ' && ' + shlex.join(cmd))
    print(run_jump(args, 'set -e\n' + '\n'.join(commands)))
