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
raw = arguments[index + 1:]
proxy = shlex.split(' '.join(raw))
expected = Path('/usr/local/mpich-4.1.3/bin/hydra_pmi_proxy')
(directory / f'mpi-launch-{host}.json').write_text(json.dumps(dict(
    raw_program=raw[0], parsed_program=proxy[0], argument_count=len(proxy))))
assert Path(proxy[0]).resolve() == expected.resolve(), repr(proxy[0])
proxy[0] = str(expected)
command = shlex.join(['docker', 'exec', config['container'], *proxy])
os.execv('/usr/bin/ssh', ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
    '-o', 'StrictHostKeyChecking=accept-new', '-o', f'UserKnownHostsFile={directory / "mpi-known-hosts"}',
    f'{config["user"]}@{host}', command])
