"""PC协调143宿主依赖缓存；文件留在绿区，回执仅传版本、路径和hash。"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shlex
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'megamoe_pr22'))
from common import connect


def main():
    parser = argparse.ArgumentParser(description='143宿主准备离线Python依赖和已有开发头文件；不安装系统包、不运行测试')
    parser.add_argument('--args-file', type=Path, required=True, help='当前阶段必须为空JSON对象')
    assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')) == {}
    task = 'pr3-host-dependencies-20261209'
    saved = Path.cwd() / 'run' / task
    saved.mkdir(exist_ok=False)
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
    (saved / 'request.json').write_text(json.dumps(dict(host='141.61.94.143', run_id=run_id)), encoding='utf-8')
    client = None
    report = dict(task_id=task, host='141.61.94.143', log_dir=str(saved), npu_tests_run=False)
    try:
        worker = Path(__file__).with_name('prepare_dependencies_host.py').read_text(encoding='utf-8')
        source = 'HOST=' + repr(report['host']) + '\nRUN_ID=' + repr(run_id) + '\n' + worker
        client = connect(report['host'])
        client.get_transport().set_keepalive(15)
        stdin, stdout, stderr = client.exec_command(
            'timeout -k 15s 710s python3 -u -B -c ' + shlex.quote(source), timeout=730)
        stdin.channel.shutdown_write()
        out, err = stdout.read(), stderr.read()
        code = stdout.channel.recv_exit_status()
        (saved / 'host.stdout.log').write_bytes(out)
        (saved / 'host.stderr.log').write_bytes(err)
        report['dependency_cache'] = json.loads(out)
        report['remote_exit_code'] = code
        report['status'] = 'passed' if code == 0 and report['dependency_cache']['status'] == 'passed' else 'failed'
    except Exception as exc:
        report.update(status='failed', error_type=type(exc).__name__)
    finally:
        if client is not None:
            client.close()
    report['saved_report'] = str(saved / 'result.json')
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
