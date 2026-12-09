"""按显式主机批次执行Host构建；Bridge回执前不视为完成。"""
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

REVISION = '84048d5e30531cd99e63d2253329a8bba417ebd0'
PINS = {'deep-jit': '18fe520b0473fc45d32d2f0e86923da707de19ab',
        'magic_enum': 'b233b96e49d371bad00300f59b5ba581100b8745'}
TASK = 'pr3-container-build-84048d5e3053'


def main():
    parser = argparse.ArgumentParser(description='PR3 Host wheel编译与隔离依赖；不执行NPU测试或设备JIT')
    parser.add_argument('--args-file', type=Path, required=True,
                        help='JSON显式指定batch及hosts；仅允许原八机子集，最多四机一批')
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert set(args) == {'batch', 'hosts'}
    assert args['batch'].isalnum() and 1 <= len(args['hosts']) <= 4
    assert len(set(args['hosts'])) == len(args['hosts']) and set(args['hosts']) <= set(HOSTS)
    root = Path.cwd() / 'run' / TASK
    inventory = json.loads((root / 'inventory/result.json').read_text(encoding='utf-8'))
    assert inventory['status'] == 'passed'
    saved = root / ('build-' + args['batch'])
    saved.mkdir(exist_ok=False)
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
    (saved / 'request.json').write_text(json.dumps(dict(run_id=run_id, **args), indent=2), encoding='utf-8')

    def build(host):
        client = None
        try:
            files = Path(__file__).resolve().parent
            values = dict(HOST=host, RUN_ID=run_id, REVISION=REVISION, PINS=PINS,
                          INNER=(files / 'build_container.py').read_text(encoding='utf-8'))
            program = '\n'.join(k + '=' + repr(v) for k, v in values.items()) + '\n'
            program += (files / 'build_host.py').read_text(encoding='utf-8')
            client = connect(host)
            client.get_transport().set_keepalive(15)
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
    report = dict(task_id=TASK, batch=args['batch'], revision=REVISION, nodes=rows,
                  log_dir=str(saved), saved_report=str(saved / 'result.json'), npu_tests_run=False)
    report['status'] = 'passed' if all(row['status'] == 'passed' for row in rows) else 'failed'
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
