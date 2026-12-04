"""在三台绿区服务器读取指定历史轮次的 AICPU 包路径证据，不启动设备用例。"""
import concurrent.futures
import datetime
import json
from pathlib import Path
import subprocess


def main():
    root = Path('/home/c00996840/ai/exp')
    folder = root / 'run/scripts' / ('weekly93-package-paths-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    def one(pair):
        host, rank = pair
        argv = ['python3', '-B', '-'] if host == '141.61.54.180' else [
            'ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host, 'python3 -B -']
        with (folder / (host + '.log')).open('xb') as log:
            try:
                source = 'FOCUS_RANK=' + repr(rank) + '\n' + NODE_SOURCE
                if globals().get('PACKAGE_MEMBERS_ONLY', False):
                    source = 'PACKAGE_MEMBERS_ONLY=True\n' + INVENTORY_SOURCE + '\n' + source
                p = subprocess.run(argv, input=source.encode(), stdout=subprocess.PIPE, stderr=log, timeout=90)
                log.write(p.stdout)
                row = json.loads(p.stdout)
                row.update(host=host, exit_code=p.returncode)
                assert p.returncode == 0 and row['status'] == 'passed'
                return row
            except Exception as exc:
                return dict(host=host, status='failed', error_type=type(exc).__name__, reason='read_saved_package_path_log')
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        hosts = list(pool.map(one, [('141.61.54.180', 5), ('141.61.54.176', 11), ('141.61.54.220', 32)]))
    report = dict(status='passed' if all(row['status'] == 'passed' for row in hosts) else 'failed',
        phase='weekly93_saved_aicpu_package_paths', read_only=True, hosts=hosts, log_dir=str(folder),
        npu_tests_run=False, processes_terminated=False, blue_hosts_used=False)
    if globals().get('PACKAGE_MEMBERS_ONLY', False):
        report['phase'] = 'weekly93_signed_aicpu_package_members'
    (folder / 'result.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
