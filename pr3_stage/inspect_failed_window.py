"""补查固定32p Combine或64p B1失败窗；仅日志、落盘记录和进程身份，不重跑。"""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import sys

from run_queued64_full import SOURCE_SHA, literal_assignments

SUBJECTS = {
    'combine32': dict(task='pr3-pod2-resumed-urma-stage-performance-20261213', iteration=6,
        phase='combine', run_id='ep32-perf-combine-urma6-R1-6288681aa5', host_start=65, count=4),
    'b1_64': dict(task='pr3-green64-resumed-full-20261213', iteration=2,
        phase='window', run_id='ep64-perf-full-urma6-B1-fdc7dfae47', host_start=57, count=8),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, required=True,
        help='显式JSON subject=combine32/b1_64；不接受任意run或主机，不启动NPU或清理进程')
    args = parser.parse_args()
    config = json.loads(args.args_file.read_text(encoding='utf-8'))
    spec = SUBJECTS[config['subject']]
    output = args.args_file.resolve().parent
    runs = Path.cwd() / 'runs'
    phase = runs / spec['task'] / str(spec['iteration']) / 'execution' / spec['phase']
    active = json.loads((phase / 'active-window.json').read_text(encoding='utf-8'))
    hosts = ['7.248.102.' + str(i) for i in range(spec['host_start'], spec['host_start'] + spec['count'])]
    assert active['hosts'] == hosts and active['run_id'] == spec['run_id']
    assert active['backend'] == 'tilexr' and active['transport'] == 'urma6'
    source = (runs / 'pr3-green64-full-main-matrix-20261213/3/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest() == SOURCE_SHA
    resource = literal_assignments(source)['RESOURCE_CODE']
    remote = Path(__file__).with_name('inspect_failed_window_remote.py').read_text(encoding='utf-8')
    compile(remote, 'failed-window-remote', 'exec')
    snapshot = runs / 'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'
    sys.path.insert(0, str(snapshot))
    import direct_ssh
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    direct_ssh.PORTS.update({host: 22 for host in hosts})
    with direct_ssh.DirectSSH(output / 'read-only-logs', HELPER) as ssh:
        def query(item):
            node, host = item
            values = dict(RUN_ID=spec['run_id'], HOST=host, NODE=node, TARGET_MASTER=hosts[0], RESOURCE_CODE=resource)
            prelude = ''.join(key + '=' + repr(value) + '\n' for key, value in values.items())
            return ssh.run(host, remote_script(remote, prelude), 'failure-' + str(node), timeout=75)
        with concurrent.futures.ThreadPoolExecutor(max_workers=spec['count']) as pool:
            nodes = list(pool.map(query, enumerate(hosts)))
    assert all(n.get('status') == 'queried' for n in nodes), 'diagnostic query unavailable; no workload rerun'
    report = dict(status='PASS', purpose='bounded read-only failure evidence; not workload PASS',
        subject=config['subject'], npu_workloads_started=False, window_identity={key: active[key] for key in
        ('run_id', 'control', 'backend', 'transport', 'mode', 'trial', 'worker_sha256', 'candidate',
         'bootstrap_port', 'window_seconds', 'deadline_epoch') if key in active}, nodes=nodes)
    # Host可能在创建本地result之前失败，保留控制器已经保存的有限错误摘要。
    for name in ('nodes.json', 'nodes-with-records.json'):
        p = phase / name
        if p.is_file() and p.stat().st_size <= 4 * 1024 * 1024:
            data = json.loads(p.read_text(encoding='utf-8'))
            rows = data.get('nodes', []) if isinstance(data, dict) else data
            report[name] = [{key: row[key] for key in ('host', 'node', 'status', 'stage', 'reason',
                'exit_code', 'cleanup_confirmed') if key in row} for row in rows]
    (output / 'failed-window-evidence.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    # PID很多时保留全量安全选字段于绿区；跨区返回分类计数和前8条。
    for node in nodes:
        node['device_process_count'] = len(node['device_processes'])
        node['device_process_match_counts'] = {key: sum(p.get(key) is True for p in node['device_processes'])
            for key in ('argv_contains_target_run', 'torch_spawn', 'master_address_matches',
                        'master_port_in_target_case_set', 'jit_cache_contains_target_run')}
        node['device_processes'] = node['device_processes'][:8]
    assert len(json.dumps(report).encode()) < 60000, 'selected output too large; read saved evidence without rerun'
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
