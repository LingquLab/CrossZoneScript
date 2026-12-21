# Copyright (c) 2026 TileXR Project.
# 经本会话已授权的 SSH 入口分发固定提交和操作脚本，只回传有界 JSON。
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
revision = args['revision']
assert len(revision) == 40 and all(c in '0123456789abcdef' for c in revision)
key = Path('D:/work/盘古训练关键问题/pem')
if key.is_dir():
    key = key / 'public_huabei3_fp8.pem'
assert key.is_file()
endpoint = 'root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com'
ssh_port=int(args.get('ssh_port',32682))
assert ssh_port in (32682,32532,31587,30851,30784)
ssh = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=yes',
       '-o', 'ConnectTimeout=10', '-i', str(key), '-p', str(ssh_port), endpoint]
remote_root = '/home/ma-user/modelarts/user-job-dir/clock/urma8p-' + revision[:12]
args['root'] = remote_root
log_tag=args['action']+'-'+str(args.get('peer_bytes','meta'))+'-'+args.get('run_tag','default')
assert len(log_tag)<120 and all(c.isalnum() or c in '-_' for c in log_tag)
logs = Path.cwd() / ('operations-' + revision[:12]) / log_tag
logs.mkdir(parents=True,exist_ok=True)

def run(argv, label, timeout=180, **kwargs):
    with (logs / (label + '.log')).open('wb') as log:
        result = subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT, timeout=timeout, **kwargs)
    if result.returncode:
        print(json.dumps({'stage': label, 'exit_code': result.returncode,
                          'detail': 'Operation failed; detailed log retained green-local.'}), flush=True)
        raise RuntimeError(label + ' failed')

if args['action'] == 'build':
    repo = Path.cwd() / ('candidate-' + revision[:12])
    repo.mkdir()
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0')
    run(['git', 'init', '-q', str(repo)], 'git-init')
    run(['git', '-C', str(repo), 'remote', 'add', 'origin', 'https://github.com/LingquLab/TileXR.git'], 'git-remote')
    run(['git', '-C', str(repo), 'fetch', '--depth', '1', 'origin', revision], 'candidate-fetch', env=env)
    run(['git', '-C', str(repo), 'checkout', '--detach', revision], 'candidate-checkout', env=env)
    actual = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()
    assert actual == revision
    run(['git', '-C', str(repo), 'submodule', 'update', '--init', '--depth', '1', '--',
         '3rdparty/spdlog', '3rdparty/picojson'], 'submodules', timeout=240, env=env)
    archive = Path.cwd() / ('candidate-' + revision[:12] + '.tar.gz')
    def filtered(member):
        return None if '.git' in Path(member.name).parts else member
    with tarfile.open(archive, 'w:gz') as output:
        for child in repo.iterdir():
            if child.name != '.git':
                output.add(child, arcname=child.name, filter=filtered)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    args['archive_sha256'] = digest
    run(ssh + ['mkdir ' + shlex.quote(remote_root)], 'remote-directory', timeout=30)
    with archive.open('rb') as payload:
        run(ssh + ['cat > ' + shlex.quote(remote_root + '/candidate.tar.gz')],
            'source-upload-stream', timeout=180, stdin=payload)

if args['action'] == 'restore_saved_archive_build':
    assert (args.get('job_id'),ssh_port) in (('5a55207d-e8dd-4581-b653-43a93bb43019',32532),('738a007a-b3ad-4b23-99a3-18e2ae06ef1f',31587))
    archive=Path.cwd()/('candidate-'+revision[:12]+'.tar.gz')
    assert archive.is_file() and hashlib.sha256(archive.read_bytes()).hexdigest()==args['archive_sha256']
    repo=Path.cwd()/('candidate-'+revision[:12])
    assert subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip()==revision
    probe='mkdir -p '+shlex.quote(remote_root)+' && test ! -e '+shlex.quote(remote_root+'/source')+' && test ! -e '+shlex.quote(remote_root+'/build.log')+' && test ! -e '+shlex.quote(remote_root+'/build-manifest.json')
    run(ssh+[probe],'verify-new-environment-build-not-started',timeout=30)
    with archive.open('rb') as payload:
        run(ssh+['cat > '+shlex.quote(remote_root+'/candidate.tar.gz')],'saved-source-upload',timeout=180,stdin=payload)
    args['action']='build'

if args['action'] == 'resume_upload_build':
    archive = Path.cwd() / ('candidate-' + revision[:12] + '.tar.gz')
    assert archive.is_file()
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert digest == args['archive_sha256'], 'Saved source archive differs'
    repo = Path.cwd() / 'candidate'
    actual = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()
    assert actual == revision
    run(ssh + ['test ! -e ' + shlex.quote(remote_root + '/source')], 'verify-build-not-started', timeout=30)
    with archive.open('rb') as payload:
        run(ssh + ['cat > ' + shlex.quote(remote_root + '/candidate.tar.gz')],
            'source-upload-stream', timeout=180, stdin=payload)
    args['action'] = 'build'

worker = Path(__file__).with_name('remote_worker.py').read_text(encoding='utf-8')
command = 'python3 - ' + shlex.quote(json.dumps(args, separators=(',', ':')))
result = subprocess.run(ssh + [command], input=worker, capture_output=True, text=True, timeout=args.get('timeout', 720) + 30)
(logs / 'remote-stdout.log').write_text(result.stdout, encoding='utf-8')
(logs / 'remote-stderr.log').write_text(result.stderr, encoding='utf-8')
count = 0
for line in result.stdout.splitlines():
    try:
        record = json.loads(line)
    except ValueError:
        continue
    if isinstance(record, dict) and record.get('task') == 'urma8p':
        print(json.dumps(record, ensure_ascii=False), flush=True)
        count += 1
assert count, 'No bounded result returned; saved SSH logs require inspection'
assert result.returncode == 0, 'Remote operation failed; see bounded result'
