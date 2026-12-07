"""通过指定 SSH 入口准备官方 HCCL Test，构建日志保留在远端任务目录。"""
import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True, type=Path)
args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
key = Path(args['key'])
assert key.is_file()
remote = (Path(__file__).parent / 'hccl_prepare_remote.py').read_text()
command = ('source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && ' +
           'python3 -c ' + shlex.quote(remote) + ' ' + shlex.quote(args['root']))
ssh = [shutil.which('ssh'), '-n', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
       '-o', 'ConnectTimeout=12', '-o', 'ServerAliveInterval=15', '-i', str(key),
       '-p', str(args['port']), args['user'] + '@' + args['host'], command]
result = subprocess.run(ssh, capture_output=True, text=True, timeout=340)
assert result.returncode == 0, 'HCCL preparation failed with SSH exit ' + str(result.returncode)
print(json.dumps(json.loads(result.stdout.splitlines()[-1])))
