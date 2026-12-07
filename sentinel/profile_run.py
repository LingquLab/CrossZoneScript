"""将固定版本采集脚本送入独立安装目录，前台运行 Sentinel 阶段分析。"""
import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True, type=Path)
args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
key = Path(args['key'])
assert key.is_file() and args['phase'] in ('smoke', 'matrix', 'report', 'repair_cli')
assert re.fullmatch('[a-f0-9]{40}', args['revision'])
ssh = [shutil.which('ssh'), '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
       '-o', 'ConnectTimeout=12', '-o', 'ServerAliveInterval=15', '-i', str(key),
       '-p', str(args['port']), args['user'] + '@' + args['host']]
path = args['root'] + '/profile_runner.py'
with (Path(__file__).parent / 'profile_run_remote.py').open('rb') as stream:
    sent = subprocess.run([*ssh, 'cat > ' + shlex.quote(path)], stdin=stream, capture_output=True, timeout=40)
assert sent.returncode == 0, 'Profile runner transfer failed'
command = ('source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && ' +
           shlex.join(['python3', path, args['root'], args['phase'], args['revision']]))
result = subprocess.run([*ssh, command], capture_output=True, text=True, timeout=1050)
if result.returncode:
    detail = result.stderr.splitlines()[-1] if result.stderr.splitlines() else 'No saved stderr summary'
    raise SystemExit('Profile execution failed: ' + detail[:1000])
print(json.dumps(json.loads(result.stdout.splitlines()[-1])))
