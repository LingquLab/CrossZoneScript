"""PC上传已校验离线依赖，在指定宿主建立独立环境并构建固定Host wheel。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shlex
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'megamoe_pr22'))
from common import HOSTS, connect

REVISION = '84048d5e30531cd99e63d2253329a8bba417ebd0'
PINS = {'deep-jit': '18fe520b0473fc45d32d2f0e86923da707de19ab',
        'magic_enum': 'b233b96e49d371bad00300f59b5ba581100b8745'}


def main():
    parser = argparse.ArgumentParser(description='项目私有宿主环境与Host wheel编译，不进入容器或运行设备测试')
    parser.add_argument('--args-file', type=Path, required=True, help='JSON指定batch、hosts；resume_canary和cann_dependencies默认false，分别续作原canary或选用已补齐CANN依赖的缓存')
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert {'batch', 'hosts'} <= set(args) <= {'batch', 'hosts', 'resume_canary', 'cann_dependencies'} and args['batch'].isalnum()
    resume = args.get('resume_canary', False)
    extended = args.get('cann_dependencies', False)
    assert type(resume) is bool and type(extended) is bool
    assert 1 <= len(args['hosts']) <= 4 and len(set(args['hosts'])) == len(args['hosts'])
    assert set(args['hosts']) <= set(HOSTS)
    context = Path.cwd() / 'run/pr3-host-build-84048d5e3053'
    assert json.loads((context / 'inventory/result.json').read_text())['status'] == 'passed'
    saved = context / ('build-' + args['batch'])
    saved.mkdir(exist_ok=False)
    resume_stage = None
    if resume:
        assert args['hosts'] == ['141.61.94.143']
        prior = json.loads((context / 'build-canary/result.json').read_text(encoding='utf-8'))['nodes'][0]
        assert prior['host'] == '141.61.94.143' and prior['status'] == 'failed' and prior['phase'] == 'build_host_wheel'
        resume_stage = prior['build_root']
    cache_name = 'pc-cache-extended-result.json' if extended else 'pc-cache-result.json'
    cache = json.loads((Path.cwd() / 'run/pr3-host-dependencies-20261209' / cache_name).read_text(encoding='utf-8'))
    assert cache['status'] == 'passed' and cache['linux_dependency_closure_verified']
    for item in cache['artifacts']:
        assert hashlib.sha256(Path(item['path']).read_bytes()).hexdigest() == item['sha256']
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
    (saved / 'request.json').write_text(json.dumps(dict(run_id=run_id, resume_stage=resume_stage, **args)), encoding='utf-8')
    worker = Path(__file__).with_name('build_stage_host.py').read_text(encoding='utf-8')

    def build(host):
        client = None
        stage = resume_stage or '/home/c00996840/ai/DeepGEMM-Ascend/deployments/pr3-host-build-84048d5e3053-' + run_id + '-' + host.rsplit('.', 1)[1]
        assert stage.startswith('/home/c00996840/ai/DeepGEMM-Ascend/deployments/pr3-host-build-84048d5e3053-')
        try:
            client = connect(host)
            client.get_transport().set_keepalive(15)
            allocate = ("import json,pathlib;p=pathlib.Path(" + repr(stage) + ");assert p.absolute()==p.resolve();"
                "p.mkdir(exist_ok=False);(p/'wheelhouse').mkdir();"
                "(p/'owner.json').write_text(json.dumps({'task':'pr3-host-build-84048d5e3053','npu_tests_run':False}))")
            if not resume:
                _, stdout, stderr = client.exec_command('python3 -B -c ' + shlex.quote(allocate), timeout=20)
                out, err = stdout.read(), stderr.read()
                assert stdout.channel.recv_exit_status() == 0, 'host_stage_allocation_failed'
                with client.open_sftp() as sftp:
                    sftp.get_channel().settimeout(120)
                    for item in cache['artifacts']:
                        target = stage + ('/wheelhouse/' if item['name'].endswith('.whl') else '/') + item['name']
                        sftp.put(item['path'], target)
            values = dict(HOST=host, STAGE=stage, REVISION=REVISION, PINS=PINS, RESUME_MODE=resume, ATTEMPT=run_id,
                          ARTIFACTS=[{k: item[k] for k in ('name', 'size', 'sha256')} for item in cache['artifacts']])
            source = '\n'.join(k + '=' + repr(v) for k, v in values.items()) + '\n' + worker
            stdin, stdout, stderr = client.exec_command('timeout -k 15s 980s /usr/bin/python3 -u -B -c ' + shlex.quote(source), timeout=1000)
            stdin.channel.shutdown_write()
            out, err = stdout.read(), stderr.read()
            code = stdout.channel.recv_exit_status()
            (saved / (host + '.stdout.log')).write_bytes(out)
            (saved / (host + '.stderr.log')).write_bytes(err)
            row = json.loads(out)
            assert row['host'] == host
            row['remote_exit_code'] = code
            if code:
                row['status'] = 'failed'
            return row
        except Exception as exc:
            return dict(host=host, status='failed', build_root=stage, error_type=type(exc).__name__, npu_tests_run=False)
        finally:
            if client is not None:
                client.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(build, args['hosts']))
    report = dict(task_id='pr3-host-build-84048d5e3053', batch=args['batch'], revision=REVISION,
        execution_context='host', nodes=rows, log_dir=str(saved), saved_report=str(saved / 'result.json'), npu_tests_run=False)
    report['status'] = 'passed' if all(row['status'] == 'passed' for row in rows) else 'failed'
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
