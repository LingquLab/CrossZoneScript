#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""复用已核对的源码归档，在可登录节点执行首次构建，禁止重放已有构建。"""
import hashlib
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import connect
from prepare import REVISION, ROOT, REMOTE


def main():
    logging.disable(logging.CRITICAL)
    prior = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(prior / 'urma-bench' / 'ssh-deps'))
    report = {'revision': REVISION, 'status': 'FAIL', 'benchmark_started': False}
    stage = 'prior_evidence'
    client = None
    try:
        saved = json.loads((ROOT.parent / 'first48-prepare.json').read_text(encoding='utf-8'))
        assert saved['build']['stage'] == 'node1_deploy'
        assert saved['build']['error_type'] == 'AuthenticationException'
        assert saved['benchmark_started'] is False
        manifest = json.loads((ROOT / 'source-manifest.json').read_text(encoding='utf-8'))
        assert manifest['revision'] == REVISION
        assert {x['file'] for x in manifest['archives']} == {'source.tar', 'spdlog.tar', 'picojson.tar'}
        for item in manifest['archives']:
            assert hashlib.sha256((ROOT / item['file']).read_bytes()).hexdigest() == item['sha256']
        stage = 'claim'
        with (ROOT / 'resume-build-attempt.json').open('x', encoding='utf-8') as stream:
            json.dump({'revision': REVISION}, stream)
        stage = 'authenticate'
        errors = []
        # 仅认证失败时尝试下一台；任何部署或构建开始后都不切换节点重放。
        for node in (0, 1, 4):
            try:
                client = connect(node)
                report['build_node'] = node
                break
            except Exception as exc:
                errors.append({'node': node, 'error_type': type(exc).__name__})
        report['authentication_failures'] = errors
        if client is None:
            raise RuntimeError('NO_AUTHENTICATED_BUILD_NODE')
        stage = 'deploy'
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(90)
            sftp.mkdir(REMOTE, mode=0o700)
            for item in manifest['archives']:
                sftp.put(str(ROOT / item['file']), REMOTE + '/' + item['file'])
            sftp.put(str(ROOT / 'source-manifest.json'), REMOTE + '/source-manifest.json')
            sftp.put(str(Path(__file__).with_name('remote_build.py')), REMOTE + '/remote_build.py')
        stage = 'build'
        command = shlex.join(['timeout', '-k', '10', '1450', 'python3', REMOTE + '/remote_build.py', REMOTE])
        stdin, stdout, stderr = client.exec_command(command, timeout=1470)
        stdin.close()
        raw, errors = stdout.read(64000), stderr.read(16000)
        rc = stdout.channel.recv_exit_status()
        (ROOT / 'resume-build.stdout.json').write_bytes(raw)
        (ROOT / 'resume-build.stderr.log').write_bytes(errors)
        report.update(exit_code=rc, stderr_bytes=len(errors))
        if raw:
            result = json.loads(raw)
            assert result['revision'] == REVISION
            report['build'] = result
        if rc or errors or report.get('build', {}).get('status') != 'PASS':
            raise RuntimeError('BUILD_DID_NOT_PASS')
        report['status'] = 'PASS'
    except Exception as exc:
        report.update(stage=stage, error_type=type(exc).__name__)
    finally:
        if client is not None:
            client.close()
    (ROOT.parent / 'first48-resume-build.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report), flush=True)
    return 0 if report['status'] == 'PASS' else 2


if __name__ == '__main__':
    raise SystemExit(main())
