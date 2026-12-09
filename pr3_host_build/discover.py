"""发现宿主已有依赖，便于在隔离环境中完成后续构建。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import shlex
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'megamoe_pr22'))
from common import HOSTS, connect


def main():
    parser = argparse.ArgumentParser(description='限定目录发现宿主依赖；不进入容器或执行设备测试')
    parser.add_argument('--args-file', type=Path, required=True, help='当前必须为空JSON对象')
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')) == {}
    root = Path.cwd() / 'run/pr3-host-build-84048d5e3053'
    assert json.loads((root / 'inventory/result.json').read_text())['status'] == 'passed'
    saved = root / 'discover'
    saved.mkdir(exist_ok=False)
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
    (saved / 'request.json').write_text(json.dumps(dict(run_id=run_id, hosts=HOSTS)), encoding='utf-8')
    worker = Path(__file__).with_name('discover_host.py').read_text(encoding='utf-8')

    def inspect(host):
        client = None
        try:
            program = 'HOST=' + repr(host) + '\nRUN_ID=' + repr(run_id) + '\n' + worker
            client = connect(host)
            client.get_transport().set_keepalive(15)
            stdin, stdout, stderr = client.exec_command(
                'timeout -k 10s 260s python3 -u -B -c ' + shlex.quote(program), timeout=275)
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

    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(inspect, HOSTS))
    report = dict(task_id='pr3-host-build-84048d5e3053', phase='host_discover', nodes=rows,
                  log_dir=str(saved), saved_report=str(saved / 'result.json'), npu_tests_run=False)
    report['status'] = 'passed' if all(row['status'] == 'passed' for row in rows) else 'failed'
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
