"""对齐已失败64p两窗及当前控制器时间线；仅57执行CPU timeout语义检查。"""
import argparse
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import sys

from run_queued64_full import BASE_SHA, SOURCE_SHA, literal_assignments

RUN_IDS = ['ep64-perf-full-urma6-B1-fdc7dfae47', 'ep64-perf-full-urma6p2-A1-0eb7b39148']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, required=True,
        help='显式JSON对象；固定57–64主机及两个已失败run；不启动NPU，57仅创建一个3秒sleep并验证1秒timeout，不终止其他进程')
    args = parser.parse_args()
    assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    output = args.args_file.resolve().parent
    runs = Path.cwd() / 'runs'
    source = (runs / 'pr3-green64-full-main-matrix-20261213/3/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest() == SOURCE_SHA
    resource = literal_assignments(source)['RESOURCE_CODE']
    base = (runs / 'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(base.encode()).hexdigest() == BASE_SHA
    payload = next(ast.literal_eval(n.value) for n in ast.parse(base).body if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == 'PAYLOAD' for t in n.targets))
    remote = Path(__file__).with_name('inspect_64_exit143_remote.py').read_text(encoding='utf-8')
    compile(remote, 'exit143-remote', 'exec')
    snapshot = runs / 'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'
    sys.path.insert(0, str(snapshot))
    import direct_ssh
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    hosts = ['7.248.102.' + str(i) for i in range(57, 65)]
    direct_ssh.PORTS.update({host: 22 for host in hosts})
    with direct_ssh.DirectSSH(output / 'cpu-controller-logs', HELPER) as ssh:
        def query(host):
            values = dict(HOST=host, RUN_IDS=RUN_IDS, RESOURCE_CODE=resource, COMMON=payload['common'])
            prelude = ''.join(key + '=' + repr(value) + '\n' for key, value in values.items())
            return ssh.run(host, remote_script(remote, prelude), 'exit143-' + host.rsplit('.', 1)[1], timeout=90)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            nodes = list(pool.map(query, hosts))
    assert len(nodes) == 8 and all(n.get('status') == 'queried' for n in nodes), 'some scoped diagnostics unavailable'
    assert nodes[0]['cpu_tool_test_run'] and all(not n['cpu_tool_test_run'] for n in nodes[1:])
    report = dict(status='PASS', purpose='exit143 diagnostic only; no workload PASS',
        npu_workloads_started=False, cpu_tool_test_hosts=['7.248.102.57'], nodes=nodes,
        limitation='CPU timeout exit semantics do not identify historical signal sender; current controller timeline does not prove it caused failed window termination')
    (output / 'exit143-cpu-controller-summary.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    assert len(json.dumps(report).encode()) < 30000
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
