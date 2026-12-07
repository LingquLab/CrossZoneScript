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
summary = json.loads(result.stdout.splitlines()[-1])
# 完整 per-lane 数据和 state 留在远端，只回传判断瓶颈需要的统计量。
for point in summary['results'].values():
    if point['status'] != 'passed':
        continue
    slowest = point['slowest_lane']
    point['slowest_lane'] = {name: slowest[name] for name in ('rank', 'lane', 'peer', 'total_nominal_us')}
    point['slowest_lane']['ready_wait_nominal_us'] = slowest['stages']['ready_wait']['nominal_us']
    point['stages'] = {name: {'median_nominal_us': value['nominal_us']['median'],
                            'range_nominal_us': [value['nominal_us']['min'], value['nominal_us']['max']],
                            'median_share': value['share']['median']}
                       for name, value in point['stages'].items()}
    for tile in point['tiles']:
        for name, value in list(tile.items()):
            if isinstance(value, dict):
                tile[name] = {'median_nominal_us': value['nominal_us']['median'],
                              'range_nominal_us': [value['nominal_us']['min'], value['nominal_us']['max']],
                              'sample_intervals': [value['intervals']['min'], value['intervals']['max']]}
payload = json.dumps(summary)
assert len(payload.encode('utf-8')) < 60000, 'Use the saved remote state for a smaller report'
print(payload)
