"""前台执行独立 Sentinel 优化验证，保留云端状态和原始报告供恢复及复核。"""
import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True, type=Path)
args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
assert args['phase'] in ('smoke', 'correctness', 'perf', 'perf_single', 'report', 'audit')
ssh = [shutil.which('ssh'), '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
       '-o', 'ConnectTimeout=12', '-o', 'ServerAliveInterval=15', '-i', args['key'],
       '-p', str(args['port']), args['user'] + '@' + args['host']]
path = args['root'] + '/optimize_runner.py'
with (Path(__file__).parent / 'optimize_run_remote.py').open('rb') as stream:
    sent = subprocess.run([*ssh, 'cat > ' + shlex.quote(path)], stdin=stream, capture_output=True, timeout=40)
assert sent.returncode == 0, 'Runner transfer failed'
command = ('source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && ' +
           shlex.join(['python3', path, args['root'], args['phase'], args['revision']]))
result = subprocess.run([*ssh, command], capture_output=True, text=True, timeout=1050)
if result.returncode:
    raise SystemExit('Optimization validation failed: ' + result.stderr[-1500:])
summary = json.loads(result.stdout.splitlines()[-1])
assert len(json.dumps(summary).encode()) < 60000
print(json.dumps(summary))
