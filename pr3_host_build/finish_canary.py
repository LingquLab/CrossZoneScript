"""向143号已编译环境补传新增wheel，完成依赖和链接检查，不重跑编译。"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shlex
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'megamoe_pr22'))
from common import connect


def main():
    parser = argparse.ArgumentParser(description='完成143号已有Host wheel依赖和链接验收，不重编或测试设备')
    parser.add_argument('--args-file', type=Path, required=True, help='当前必须为空JSON对象')
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')) == {}
    context = Path.cwd() / 'run/pr3-host-build-84048d5e3053'
    prior = json.loads((context / 'build-canaryenvfix/result.json').read_text(encoding='utf-8'))['nodes'][0]
    assert prior['host'] == '141.61.94.143' and prior['reason'] == 'installed-pip-check_failed'
    stage = prior['build_root']
    assert stage.startswith('/home/c00996840/ai/DeepGEMM-Ascend/deployments/pr3-host-build-84048d5e3053-')
    cache_root = Path.cwd() / 'run/pr3-host-dependencies-20261209'
    base = json.loads((cache_root / 'pc-cache-result.json').read_text(encoding='utf-8'))
    cache = json.loads((cache_root / 'pc-cache-extended-result.json').read_text(encoding='utf-8'))
    assert cache['status'] == 'passed' and cache['linux_dependency_closure_verified']
    base_hashes = {row['name']: row['sha256'] for row in base['artifacts']}
    for row in cache['artifacts']:
        assert hashlib.sha256(Path(row['path']).read_bytes()).hexdigest() == row['sha256']
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
    extra = 'additional-dependencies-' + run_id
    saved = context / 'build-canarydeps'
    saved.mkdir(exist_ok=False)
    (saved / 'request.json').write_text(json.dumps(dict(stage=stage, attempt=run_id)), encoding='utf-8')
    report = dict(task_id='pr3-host-build-84048d5e3053', phase='finish_existing_host_wheel', npu_tests_run=False,
                  saved_report=str(saved / 'result.json'))
    client = None
    try:
        client = connect(prior['host'])
        client.get_transport().set_keepalive(15)
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(90)
            with sftp.open(stage + '/owner.json') as file:
                assert json.load(file) == {'task': 'pr3-host-build-84048d5e3053', 'npu_tests_run': False}
            sftp.mkdir(stage + '/' + extra)
            sftp.mkdir(stage + '/' + extra + '/wheelhouse')
            for row in cache['artifacts']:
                if row['name'] in base_hashes:
                    assert row['sha256'] == base_hashes[row['name']], 'base_dependency_changed'
                else:
                    sftp.put(row['path'], stage + '/' + extra + '/wheelhouse/' + row['name'])
        values = dict(STAGE=stage, ATTEMPT=run_id, EXTRA_DIRECTORY=extra,
            PREVIOUS_RECEIPT=Path(prior['saved_report']).name,
            ARTIFACTS=[{key: row[key] for key in ('name', 'size', 'sha256')} for row in cache['artifacts']])
        source = '\n'.join(key + '=' + repr(value) for key, value in values.items()) + '\n'
        source += Path(__file__).with_name('finish_stage_host.py').read_text(encoding='utf-8')
        _, stdout, stderr = client.exec_command('timeout -k 10s 340s /usr/bin/python3 -u -B -c ' + shlex.quote(source), timeout=355)
        out, err = stdout.read(), stderr.read()
        code = stdout.channel.recv_exit_status()
        (saved / 'host.stdout.log').write_bytes(out)
        (saved / 'host.stderr.log').write_bytes(err)
        report['nodes'] = [json.loads(out)]
        report['remote_exit_code'] = code
        report['status'] = 'passed' if code == 0 and report['nodes'][0]['status'] == 'passed' else 'failed'
    except Exception as exc:
        report.update(status='failed', error_type=type(exc).__name__)
    finally:
        if client is not None:
            client.close()
    Path(report['saved_report']).write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
