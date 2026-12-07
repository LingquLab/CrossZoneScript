"""只读重解析 Sentinel 阶段采集；不启动 NPU，也不改写正在运行的脚本。"""
import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True, type=Path)
args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
ssh = [shutil.which('ssh'), '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
       '-o', 'ConnectTimeout=12', '-i', args['key'], '-p', str(args['port']),
       args['user'] + '@' + args['host']]
with (Path(__file__).parent / 'profile_audit_remote.py').open('rb') as stream:
    result = subprocess.run([*ssh, shlex.join(['python3', '-', args['root'], args['revision']])],
                            stdin=stream, capture_output=True, text=False, timeout=210)
assert result.returncode == 0, result.stderr.decode(errors='replace')[-1500:]
assert not result.stderr and len(result.stdout) < 60000
summary = json.loads(result.stdout)
assert summary['status'] in ('audited', 'waiting')
if summary['status'] == 'audited':
    assert summary['points'] == 9
print(json.dumps(summary))
