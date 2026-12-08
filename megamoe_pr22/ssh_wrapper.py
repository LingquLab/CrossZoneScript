#!/usr/bin/env python3
"""把原入口的 worker shell 透明转发到指定现有容器。"""
import os
import shlex
import sys

HOSTS = {'141.61.94.' + str(n) for n in (99, 103, 107, 111, 139, 143, 147, 151)}
args = sys.argv[1:]
index = next((i for i, arg in enumerate(args) if arg.removeprefix('root@') in HOSTS), None)
if index is None or len(args) != index + 2:
    sys.exit('unsupported_worker_ssh_arguments')
remote = shlex.split(args[index + 1])
if len(remote) != 3 or remote[:2] != ['bash', '-lc']:
    sys.exit('worker_ssh_requires_bash_command')
command = shlex.join(['docker', 'exec', '-i', 'deepep_test_zzy', 'bash', '--noprofile', '--norc', '-c', remote[2]])
os.execv('/usr/bin/ssh', ['/usr/bin/ssh', '-T', *args[:index], args[index], command])
