"""64p BS64 TileXR B1的507015细节及占用PID身份，只读取固定日志和当前元数据。"""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import sys

from run_queued64_full import SOURCE_SHA, literal_assignments


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, required=True,
        help='显式空JSON；固定57–64和ep64-perf-full-urma6p2-B1-d8e0646ba0；仅读取worker.log、目标容器身份和NPU占用PID，57额外读7行失败边界源码，不启动NPU或终止进程')
    args = parser.parse_args()
    assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    output = args.args_file.resolve().parent
    runs = Path.cwd() / 'runs'
    source = (runs / 'pr3-green64-full-main-matrix-20261213/3/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest() == SOURCE_SHA
    resource = literal_assignments(source)['RESOURCE_CODE']
    remote = Path(__file__).with_name('inspect_bs64_device_error_remote.py').read_text(encoding='utf-8')
    compile(remote, 'bs64-device-error-remote', 'exec')
    sys.path.insert(0, str(runs / 'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    import direct_ssh
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    hosts = ['7.248.102.' + str(i) for i in range(57, 65)]
    direct_ssh.PORTS.update({host: 22 for host in hosts})
    with direct_ssh.DirectSSH(output / 'read-only-device-logs', HELPER) as ssh:
        def query(host):
            prelude = 'HOST=' + repr(host) + '\nRESOURCE_CODE=' + repr(resource) + '\n'
            return ssh.run(host, remote_script(remote, prelude), 'device-detail-' + host.rsplit('.', 1)[1], timeout=75)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            nodes = list(pool.map(query, hosts))
    assert all(node.get('status') == 'queried' for node in nodes), 'some scoped diagnostics unavailable'
    report = dict(status='PASS', purpose='507015 detail/ownership diagnostic only; not workload PASS',
        read_only=True, npu_workloads_started=False, nodes=nodes,
        limitation='Namespace/PID matches describe ownership evidence; resource overlap alone does not prove device-error cause. No process termination or device reset.')
    (output / 'bs64-device-error-identity.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    for node in nodes:
        rows = node['device_processes']
        node['process_match_counts'] = {key: sum(row.get(key) is True for row in rows) for key in
            ('same_pid_namespace_as_target', 'same_cgroup_as_target', 'innermost_pid_in_failed_log',
             'argv_contains_run', 'master_port_in_target_set', 'started_during_window')}
        node['process_query_errors'] = sum('query_error' in row for row in rows)
        node['device_processes'] = rows[:4]
    if len(json.dumps(report).encode()) > 45000:
        for node in nodes:
            node['device_processes'] = node['device_processes'][:1]
            node['first_device_details'] = node['first_device_details'][:1]
        report['stdout_compacted'] = True
    assert len(json.dumps(report).encode()) < 55000, 'read saved diagnostic; do not repeat workload'
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
