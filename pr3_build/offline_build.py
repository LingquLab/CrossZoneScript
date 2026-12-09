"""离线依赖批次及已明确失败依赖阶段的安全续作，不重放成功主机。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shlex
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import HOSTS, PINS, REVISION, TASK, connect


def main():
    parser = argparse.ArgumentParser(description='离线依赖Host构建，不执行设备测试；每批最多四机')
    parser.add_argument('--args-file', type=Path, required=True,
        help='JSON显式指定batch、hosts、resume_failed_group1；true仅续作原group1依赖失败主机')
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert set(args) == {'batch', 'hosts', 'resume_failed_group1'}
    assert type(args['resume_failed_group1']) is bool and args['batch'].isalnum()
    assert 1 <= len(args['hosts']) <= 4 and len(set(args['hosts'])) == len(args['hosts'])
    assert set(args['hosts']) <= set(HOSTS)
    root = Path.cwd() / 'run' / TASK
    saved = root / ('build-' + args['batch'])
    saved.mkdir(exist_ok=False)
    cache = json.loads((root / 'offline-dependencies/result.json').read_text(encoding='utf-8'))
    assert cache['status'] == 'passed' and len(cache['files']) == 2
    hashes = {}
    for item in cache['files']:
        file = Path(item['path'])
        assert hashlib.sha256(file.read_bytes()).hexdigest() == item['sha256']
        hashes[file.name] = item['sha256']
    stages = {}
    if args['resume_failed_group1']:
        prior = json.loads((root / 'build-group1/result.json').read_text(encoding='utf-8'))
        for row in prior['nodes']:
            if row['host'] not in args['hosts']:
                continue
            assert row['status'] == 'failed'
            failures = [c for c in row['containers'] if c.get('status') == 'failed']
            assert len(failures) == 1 and failures[0]['name'] == 'deepep_test_zzy'
            assert failures[0]['phase'] == 'isolated_dependencies'
            stages[row['host']] = failures[0]['build_root']
        assert set(stages) == set(args['hosts'])
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
    (saved / 'request.json').write_text(json.dumps(dict(run_id=run_id, stages=stages, **args), indent=2), encoding='utf-8')

    def build(host):
        client = None
        try:
            client = connect(host)
            client.get_transport().set_keepalive(15)
            remote_logs = '/home/c00996840/ai/DeepGEMM-Ascend/deployments/pr3-build-host-' + run_id
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(30)
                sftp.mkdir(remote_logs)
                sftp.mkdir(remote_logs + '/wheelhouse')
                with sftp.file(remote_logs + '/owner.json', 'wx') as marker:
                    marker.write(json.dumps(dict(task=TASK, run_id=run_id)))
                for item in cache['files']:
                    sftp.put(item['path'], remote_logs + '/wheelhouse/' + Path(item['path']).name)
            files = Path(__file__).resolve().parent
            values = dict(HOST=host, RUN_ID=run_id, REVISION=REVISION, PINS=PINS,
                INNER=(files / 'build_container.py').read_text(encoding='utf-8'),
                RESUME_STAGE=stages.get(host), OFFLINE_HASHES=hashes)
            program = '\n'.join(k + '=' + repr(v) for k, v in values.items()) + '\n'
            program += (files / 'build_host.py').read_text(encoding='utf-8')
            stdin, stdout, stderr = client.exec_command(
                'timeout -k 15s 1090s python3 -u -B -c ' + shlex.quote(program), timeout=1110)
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
            return dict(host=host, status='failed', error_type=type(exc).__name__, npu_tests_run=False)
        finally:
            if client is not None:
                client.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(build, args['hosts']))
    report = dict(task_id=TASK, batch=args['batch'], revision=REVISION, nodes=rows, log_dir=str(saved),
                  saved_report=str(saved / 'result.json'), offline_dependencies=True, npu_tests_run=False)
    report['status'] = 'passed' if all(row['status'] == 'passed' for row in rows) else 'failed'
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
