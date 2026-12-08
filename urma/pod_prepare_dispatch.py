"""从绿区 Windows 传输固定 TileXR 提交，在指定容器准备基础 WRITE 用例。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'urma'))
from native_ssh_probe import find_ssh, read_credentials
from pod_ssh_auth import auth_options

ORIGIN = 'https://github.com/LingquLab/TileXR.git'
BRANCH = 'codex/dispatch-read-write-bandwidth'


def main(args):
    revision = args['revision']
    runtime=args.get('runtime','container');assert runtime in ('host','container')
    suite=args.get('suite','dispatch');assert suite in ('dispatch','burst')
    assert len(revision) == 40 and all(c in '0123456789abcdef' for c in revision)
    work = Path.cwd() / ('tilexr-basic-prepare-' + revision[:12])
    work.mkdir(exist_ok=True)
    host = args['host']
    user, _, port, allowed = read_credentials(args['credential_file'], host)
    assert host in allowed
    ssh = find_ssh()
    scp = ssh.with_name('scp.exe' if os.name == 'nt' else 'scp')
    known = Path.home() / '.ssh/known_hosts'
    assert known.is_file()
    report = dict(revision=revision, host=host, status='FAIL', npu_test_run=False,runtime=runtime)
    stage = 'candidate_fetch'

    def git(argv, cwd=None, timeout=180):
        p = subprocess.run(['git', '-c', 'core.longpaths=true', *argv], cwd=cwd,
                           capture_output=True, timeout=timeout)
        with (work / 'git.log').open('ab') as f:
            f.write(p.stdout + p.stderr)
        assert p.returncode == 0, 'GIT_FAILED'
        return p.stdout.decode('utf-8', 'replace').strip()

    try:
        repo = work / 'source-git'
        if not repo.exists():
            git(['clone', '--no-checkout', '--depth', '1', '--branch', ('feat/urma-24x8-burst-ready' if suite=='burst' else BRANCH), ORIGIN, str(repo)])
        assert git(['remote', 'get-url', 'origin'], repo) == ORIGIN
        git(['fetch', '--depth', '1', 'origin', revision], repo)
        git(['checkout', '--detach', revision], repo)
        assert git(['rev-parse', 'HEAD'], repo) == revision
        report['tree'] = git(['rev-parse', 'HEAD^{tree}'], repo)
        sdk_revision = args.get('sdk_revision')
        if sdk_revision:
            assert len(sdk_revision) == 40 and all(c in '0123456789abcdef' for c in sdk_revision)
            git(['fetch', '--depth', '1', 'origin', sdk_revision], repo)
            assert not git(['diff', sdk_revision, revision, '--', 'CMakeLists.txt', 'src', 'include', 'cmake', '3rdparty'], repo)
            report['sdk_source_revision'] = sdk_revision
        stage = 'submodules'
        git(['submodule', 'update', '--init', '--depth', '1', '3rdparty/spdlog', '3rdparty/picojson'], repo, 300)
        archive = work / 'source.tar'
        with tarfile.open(archive, 'w') as bundle:
            for label in ('', '3rdparty/spdlog', '3rdparty/picojson'):
                location = repo / label
                digest = revision if not label else git(['rev-parse', 'HEAD'], location)
                part = work / ((label.rsplit('/', 1)[-1] or 'main') + '.tar')
                git(['archive', '--format=tar', '--output=' + str(part), digest], location)
                with tarfile.open(part) as source:
                    for member in source:
                        if label:
                            member.name = label + '/' + member.name
                        bundle.addfile(member, source.extractfile(member) if member.isfile() else None)
        sha = hashlib.sha256(archive.read_bytes()).hexdigest()
        remote = '/tmp/tilexr-basic-86d5-' + revision[:12]
        report['remote_root'] = remote
        with tempfile.TemporaryDirectory(prefix='comm-ssh-', dir=work) as helper_dir:
            helper = Path(helper_dir) / 'askpass.sh'
            helper.write_text('#!/bin/sh\nexec "$MEGAMOE_PYTHON" "$MEGAMOE_ASKPASS_READER" --askpass "$@"\n', newline='\n')
            helper.chmod(0o700)
            env = os.environ.copy()
            env.update(SSH_ASKPASS=helper.as_posix(), SSH_ASKPASS_REQUIRE='force', DISPLAY='unused:0',
                       MEGAMOE_PYTHON=Path(sys.executable).as_posix(),
                       MEGAMOE_ASKPASS_READER=(Path(__file__).resolve().parents[1] / 'urma/native_ssh_probe.py').as_posix(),
                       MEGAMOE_CREDENTIAL_FILE=args['credential_file'], MEGAMOE_TARGET_HOST=host)
            options = ['-o', 'BatchMode=no', '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=10',
                       '-o', 'ConnectionAttempts=1', '-o', 'NumberOfPasswordPrompts=1',
                       *auth_options(args,host,user,port),
                       '-o', 'UserKnownHostsFile=' + known.as_posix()]

            def remote_exec(script, budget):
                command = [str(ssh), '-T', *options, '-p', str(port), user + '@' + host, 'python3 -']
                p = subprocess.run(command, input=script.encode(), capture_output=True, env=env, timeout=budget)
                with (work / 'remote.log').open('ab') as f:
                    f.write(p.stdout + p.stderr)
                if p.returncode:
                    # Remote programs return a bounded JSON failure when started.
                    try:
                        report['remote'] = json.loads(p.stdout)
                    except ValueError:
                        report['remote_exit'] = p.returncode
                    raise RuntimeError('REMOTE_FAILED')
                return json.loads(p.stdout)

            stage = 'remote_directory'
            remote_exec('from pathlib import Path\nimport json\np=Path(' + repr(remote) + ')\np.mkdir(mode=0o700,exist_ok=True)\nprint(json.dumps({"directory_ready":True}))\n', 45)
            stage = 'archive_delivery'
            p = subprocess.run([str(scp), '-q', *options, '-P', str(port), str(archive),
                                user + '@' + host + ':' + remote + '/source.tar'],
                               stdin=subprocess.DEVNULL, capture_output=True, env=env, timeout=180)
            assert p.returncode == 0, 'SCP_FAILED'
            stage = 'host_compile' if runtime=='host' else 'container_compile'
            assert runtime=='host' or args['container']=='deepep_test_zzy'
            body = Path(__file__).with_name('remote_prepare_dispatch.py').read_text()
            script = 'TASK_ROOT_PREFIX = '+repr(args.get('root_prefix'))+'\n'+'TASK_RUNTIME = '+repr(runtime)+'\n'+'TASK_SUITE = '+repr(suite)+'\n'+'TASK_SDK_REVISION = ' + repr(sdk_revision) + '\nTASK_REVISION = ' + repr(revision) + '\nTASK_ARCHIVE = ' + repr(remote + '/source.tar') + '\nTASK_ARCHIVE_SHA256 = ' + repr(sha) + '\n' + body
            report['remote'] = remote_exec(script, 1050)
            assert report['remote'].get('result', {}).get('status') == 'PASS'
        assert git(['status', '--porcelain', '--untracked-files=no'], repo) == ''
        report['status'] = 'PASS'
    except Exception as exc:
        report.update(failure_stage=stage, error_type=type(exc).__name__)
    if isinstance(report.get('remote'), dict):
        report['npu_test_run'] = bool(report['remote'].get('npu_test_run', False))
    (work / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report['status'] == 'PASS' else 2


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    raise SystemExit(main(args))
