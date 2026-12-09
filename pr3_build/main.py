"""绿区PC协调八台容器检查；不改变既有监控任务。"""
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

TASK = 'pr3-container-build-84048d5e3053'


def remote(host, phase, saved, run_id):
    client = None
    try:
        code_dir = Path(__file__).resolve().parent
        constants = dict(HOST=host, PHASE=phase, RUN_ID=run_id,
                         INNER=(code_dir / 'inventory_container.py').read_text(encoding='utf-8'))
        source = '\n'.join(k + '=' + repr(v) for k, v in constants.items()) + '\n'
        source += (code_dir / 'host.py').read_text(encoding='utf-8')
        client = connect(host)
        client.get_transport().set_keepalive(15)
        stdin, stdout, stderr = client.exec_command(
            'timeout -k 5s 200s python3 -u -B -c ' + shlex.quote(source), timeout=215)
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


def main():
    parser = argparse.ArgumentParser(description='PR3容器编译准备，禁止设备测试；当前阶段仅静态清单')
    parser.add_argument('--args-file', type=Path, required=True, help='JSON显式指定phase=inventory')
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args == {'phase': 'inventory'}
    saved = Path.cwd() / 'run' / TASK / 'inventory'
    saved.mkdir(parents=True, exist_ok=False)
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda host: remote(host, args['phase'], saved, run_id), HOSTS))
    report = dict(task_id=TASK, phase=args['phase'], run_id=run_id, nodes=rows,
                  log_dir=str(saved), saved_report=str(saved / 'result.json'), npu_tests_run=False)
    report['status'] = 'passed' if all(row['status'] == 'passed' for row in rows) else 'failed'
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
