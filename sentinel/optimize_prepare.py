"""通过固定 Git 提交准备 Sentinel 合并尾块发送的独立安装，CPU 构建使用两个并发任务。"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True, type=Path)
args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
revision = args['revision']
assert re.fullmatch('[a-f0-9]{40}', revision)
baseline_revision = args.get('baseline_revision', '')
assert not baseline_revision or re.fullmatch('[a-f0-9]{40}', baseline_revision)
key = Path(args['key'])
assert key.is_file()
os.environ.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never', MSYS2_ARG_CONV_EXCL='*')
workspace = Path(tempfile.mkdtemp(prefix='sentinel-optimize-', dir=Path.cwd())).resolve()
source = workspace / 'source'
ssh = [shutil.which('ssh'), '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
       '-o', 'ConnectTimeout=12', '-o', 'ServerAliveInterval=15', '-i', str(key),
       '-p', str(args['port']), args['user'] + '@' + args['host']]
with (workspace / 'prepare.log').open('wb') as log:
    def run(command, timeout, **kwargs):
        return subprocess.check_output(command, stderr=log, timeout=timeout, **kwargs)
    run(['git', 'init', '--quiet', str(source)], 30)
    run(['git', '-C', str(source), 'remote', 'add', 'origin', 'https://github.com/LingquLab/TileXR.git'], 30)
    run(['git', '-C', str(source), 'fetch', '--quiet', '--no-tags', 'origin', revision], 180)
    assert run(['git', '-C', str(source), 'rev-parse', revision + '^{commit}'], 30).decode().strip() == revision
    archive = workspace / 'source.tar'
    run(['git', '-C', str(source), 'archive', '--format=tar', '-o', str(archive), revision], 30)
    remote_archive = args['root'] + '/optimize-source-' + revision + '.tar'
    with archive.open('rb') as stream:
        run([*ssh, 'test ! -e ' + shlex.quote(remote_archive) + ' && cat > ' + shlex.quote(remote_archive)],
            150, stdin=stream)
    with (Path(__file__).parent / 'optimize_build.sh').open('rb') as stream:
        output = run([*ssh, shlex.join(['bash', '-s', '--', args['root'], revision, baseline_revision])],
                     1000, stdin=stream)
result = json.loads(output.decode().splitlines()[-1])
assert result['revision'] == revision and result['shared_host_and_worker']
print(json.dumps(result))
