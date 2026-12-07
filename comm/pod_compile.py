"""Deliver a pinned DeepGEMM candidate and compile in the approved POD container."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'urma'))
from native_ssh_probe import find_ssh, read_credentials

ORIGIN = 'https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git'
BRANCH = 'codex/migrate-comm-scenarios'


def main(args):
    revision = args['revision']
    assert len(revision) == 40 and all(c in '0123456789abcdef' for c in revision)
    work = Path.cwd() / ('comm-compile-' + revision[:12])
    work.mkdir(exist_ok=True)
    host = args['host']
    user, _, port, allowed = read_credentials(args['credential_file'], host)
    assert host in allowed
    ssh = find_ssh()
    scp = ssh.with_name('scp.exe' if os.name == 'nt' else 'scp')
    known = Path.home() / '.ssh/known_hosts'
    assert known.is_file()
    report = dict(revision=revision, host=host, status='FAIL', npu_test_run=False)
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
            git(['clone', '--no-checkout', '--depth', '1', '--branch', BRANCH, ORIGIN, str(repo)])
        assert git(['remote', 'get-url', 'origin'], repo) == ORIGIN
        git(['fetch', '--depth', '1', 'origin', revision], repo)
        git(['checkout', '--detach', revision], repo)
        assert git(['rev-parse', 'HEAD'], repo) == revision
        report['tree'] = git(['rev-parse', 'HEAD^{tree}'], repo)
        stage = 'submodules'
        git(['submodule', 'update', '--init', '--depth', '1', 'third-party/deep-jit', 'third-party/magic_enum'], repo, 300)
        archive = work / 'source.tar'
        with tarfile.open(archive, 'w') as bundle:
            for label in ('', 'third-party/deep-jit', 'third-party/magic_enum'):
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
        remote = '/tmp/comm-86d5-' + revision[:12]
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
                       '-o', 'PreferredAuthentications=password', '-o', 'PubkeyAuthentication=no',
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
            stage = 'container_compile'
            entry = {'host-rebuild':'remote_rebuild.py', 'single-host-tests':'remote_single_tests.py'}.get(args.get('action'), 'remote_compile.py')
            body = Path(__file__).with_name(entry).read_text()
            script = 'CONFIG = ' + repr(dict(root=remote, sha256=sha, revision=revision,
                                            container=args['container'], toolchain=args.get('toolchain'))) + '\n' + body
            report['remote'] = remote_exec(script, 1450 if args.get('action') in ('host-rebuild', 'single-host-tests') else 1140)
            assert report['remote']['status'] == 'PASS'
            report['npu_test_run'] = bool(report['remote'].get('npu_test_run', False))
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
