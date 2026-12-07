"""通过用户指定的 SSH 入口准备固定提交的 Sentinel 实机验证产物，日志保存在任务目录。"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile


REPOSITORY = 'https://github.com/LingquLab/TileXR.git'
SCRIPT_DIR = Path(__file__).resolve().parent


def run(arguments, log, timeout, **kwargs):
    with log.open('ab') as errors:
        return subprocess.check_output(arguments, stderr=errors, timeout=timeout, **kwargs)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    candidate, baseline = args['candidate'], args['baseline']
    assert all(re.fullmatch('[a-f0-9]{40}', value) for value in (candidate, baseline))
    key = Path(args['key'])
    assert key.is_file()
    ssh = [shutil.which('ssh'), '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
           '-o', 'ConnectTimeout=12', '-o', 'ServerAliveInterval=15', '-i', str(key),
           '-p', str(args['port']), args['user'] + '@' + args['host']]
    os.environ.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never', MSYS2_ARG_CONV_EXCL='*')
    workspace = Path(tempfile.mkdtemp(prefix='sentinel-prepare-', dir=Path.cwd())).resolve()
    log = workspace / 'driver.log'
    source = workspace / 'source'
    stage = 'fetch_source'
    root = ''
    try:
        run(['git', 'init', '--quiet', str(source)], log, 30)
        run(['git', '-C', str(source), 'remote', 'add', 'origin', REPOSITORY], log, 30)
        run(['git', '-C', str(source), 'fetch', '--quiet', '--no-tags', 'origin', candidate, baseline], log, 240)
        for revision in (candidate, baseline):
            assert run(['git', '-C', str(source), 'rev-parse', revision + '^{commit}'], log, 30).decode().strip() == revision
        changed = run(['git', '-C', str(source), 'diff', '--name-only', baseline, candidate,
                       '--', 'src', 'include', 'tools', 'tests', 'CMakeLists.txt'], log, 30).decode().splitlines()
        assert changed == ['src/collectives/kernels/tilexr_alltoall_mem_sentinel_kernel.cpp']
        run(['git', '-C', str(source), 'checkout', '--quiet', '--detach', candidate], log, 60)
        run(['git', '-C', str(source), 'submodule', 'update', '--init', '--',
             '3rdparty/spdlog', '3rdparty/picojson'], log, 300)
        for label, revision in (('candidate', candidate), ('baseline', baseline)):
            run(['git', '-C', str(source), 'archive', '--format=tar', '-o',
                 str(workspace / (label + '.tar')), revision], log, 60)
        for name in ('spdlog', 'picojson'):
            module = source / '3rdparty' / name
            pointer = run(['git', '-C', str(source), 'rev-parse', candidate + ':3rdparty/' + name], log, 30).decode().strip()
            assert run(['git', '-C', str(module), 'rev-parse', 'HEAD'], log, 30).decode().strip() == pointer
            run(['git', '-C', str(module), 'archive', '-o', str(workspace / (name + '.tar')), pointer], log, 60)
        stage = 'transfer'
        root = run([*ssh, 'umask 077; mktemp -d "$PWD/tilexr-sentinel-ub.XXXXXXXX"'], log, 30).decode().strip()
        assert root.startswith('/') and re.fullmatch(r'/.*/tilexr-sentinel-ub\.[A-Za-z0-9]+', root)
        payload = workspace / 'payload.tar.gz'
        with tarfile.open(payload, 'w:gz') as archive:
            for name in ('candidate.tar', 'baseline.tar', 'spdlog.tar', 'picojson.tar'):
                archive.add(workspace / name, arcname=name)
            archive.add(SCRIPT_DIR / 'prepare.sh', arcname='prepare.sh')
        with payload.open('rb') as stream:
            run([*ssh, 'tar -xzf - -C ' + shlex.quote(root)], log, 180, stdin=stream)
        stage = 'build'
        output = run([*ssh, shlex.join(['bash', root + '/prepare.sh', root, candidate, baseline])], log, 1200)
        manifest = json.loads(output.decode('utf-8').splitlines()[-1])
        assert manifest['candidate_revision'] == candidate and manifest['baseline_revision'] == baseline
        (workspace / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        print(json.dumps(manifest))
    except (OSError, ValueError, AssertionError, subprocess.SubprocessError) as error:
        if isinstance(error, subprocess.CalledProcessError):
            detail = error.output.decode('utf-8', errors='replace')[-700:]
        else:
            detail = type(error).__name__
        print(json.dumps({'phase': stage, 'root': root, 'status': 'failed', 'detail': detail}), file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
