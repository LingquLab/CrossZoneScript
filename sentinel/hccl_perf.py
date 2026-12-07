"""向独立验证目录传入固定版本的对照脚本，前台执行或只读汇总。"""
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
assert args['phase'] in ('smoke', 'matrix', 'report', 'recover', 'repair_smoke', 'recover_matrix', 'repair_device')
ssh = [shutil.which('ssh'), '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
       '-o', 'ConnectTimeout=12', '-o', 'ServerAliveInterval=15', '-i', str(key),
       '-p', str(args['port']), args['user'] + '@' + args['host']]
device_only = args.get('device_only', False)
assert type(device_only) is bool
remote_path = args['root'] + '/hccl-compare/' + ('perf_device_runner.py' if device_only else 'perf_runner.py')
with (Path(__file__).parent / 'hccl_perf_remote.py').open('rb') as source:
    sent = subprocess.run([*ssh, 'cat > ' + shlex.quote(remote_path)], stdin=source,
                          capture_output=True, timeout=40)
assert sent.returncode == 0, 'Comparison runner transfer failed'
command = ('source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && ' +
           shlex.join(['python3', remote_path, args['root'], args['phase']] + (['device'] if device_only else [])))
result = subprocess.run([*ssh, command], capture_output=True, text=True, timeout=1050)
if result.returncode:
    detail = result.stderr.splitlines()[-1] if result.stderr.splitlines() else 'No stderr summary'
    raise SystemExit('Comparison execution failed: ' + detail[:1000])
print(json.dumps(json.loads(result.stdout.splitlines()[-1])))
