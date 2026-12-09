#!/usr/bin/env python3
# 功能：Hydra 经既有免密 SSH 在本任务容器内启动 proxy，不复制 SSH 私钥。
# 参数只允许任务清单中的主机和 MPICH proxy；关闭本机自动 fork 后同样处理首台主机。
import json
import os
from pathlib import Path
import shlex
import sys

directory = Path(__file__).resolve().parent
config = json.loads((directory / 'mpi_hosts.json').read_text())
arguments = sys.argv[1:]
index = next(i for i, value in enumerate(arguments) if value in config['hosts'])
host = arguments[index]
proxy = arguments[index + 1:]
if len(proxy) == 1:
    proxy = shlex.split(proxy[0])
assert proxy[0] == '/usr/local/mpich-4.1.3/bin/hydra_pmi_proxy'
command = shlex.join(['docker', 'exec', config['container'], *proxy])
os.execv('/usr/bin/ssh', ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
    '-o', 'StrictHostKeyChecking=accept-new', '-o', f'UserKnownHostsFile={directory / "mpi-known-hosts"}',
    f'{config["user"]}@{host}', command])
