"""绿区PC协调宿主环境核验，使用已有认证与固定八机列表。"""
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
    parser = argparse.ArgumentParser(description='八台宿主环境及资源静态核验；不执行设备测试')
    parser.add_argument('--args-file', type=Path, required=True, help='JSON参数；当前阶段必须为空对象')
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')) == {}
    task = 'pr3-host-build-84048d5e3053'
    saved = Path.cwd() / 'run' / task / 'inventory'
    saved.mkdir(parents=True, exist_ok=False)
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
    (saved / 'request.json').write_text(json.dumps(dict(run_id=run_id, hosts=HOSTS)), encoding='utf-8')
    files = Path(__file__).resolve().parent
    metadata = (files.parent / 'pr3_build/inventory_container.py').read_text(encoding='utf-8')
    counts = (files.parent / 'npu_monitor/counts.py').read_text(encoding='utf-8')
    worker = (files / 'inventory_host.py').read_text(encoding='utf-8')

    def inspect(host):
        client = None
        try:
            values = dict(HOST=host, RUN_ID=run_id, METADATA=metadata)
            program = '\n'.join(k + '=' + repr(v) for k, v in values.items()) + '\n' + counts + '\n' + worker
            client = connect(host)
            client.get_transport().set_keepalive(15)
            stdin, stdout, stderr = client.exec_command(
                'timeout -k 10s 440s python3 -u -B -c ' + shlex.quote(program), timeout=455)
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
    report = dict(task_id=task, phase='host_inventory', execution_context='host', nodes=rows,
                  log_dir=str(saved), saved_report=str(saved / 'result.json'), npu_tests_run=False)
    report['status'] = 'passed' if all(row['status'] == 'passed' for row in rows) else 'failed'
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
