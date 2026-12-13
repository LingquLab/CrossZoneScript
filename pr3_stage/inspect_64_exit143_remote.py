"""64p退出143的CPU工具语义及当前控制器时间线；不执行NPU。"""
import datetime
import json
import os
from pathlib import Path
import subprocess
import types


def utc(epoch):
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).isoformat()


def main():
    resources = types.ModuleType('resources')
    exec(compile(RESOURCE_CODE, 'resource-probe', 'exec'), resources.__dict__)
    state = resources.snapshot()
    boot = next(float(line.split()[1]) for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime '))
    hz = os.sysconf('SC_CLK_TCK')
    exits = {}
    for run_id in RUN_IDS:
        result = Path('/run/deepep-tilexr-pr3/out') / run_id / 'result.json'
        assert result.is_file()
        exits[run_id] = result.stat().st_mtime
    def process(pid):
        path = Path('/proc') / str(pid)
        stat = (path / 'stat').read_text().rsplit(')', 1)[1].split()
        start = boot + int(stat[19]) / hz
        return dict(pid=pid, parent_pid=int(stat[1]), state=stat[0], start_utc=utc(start),
            starts_after_window_result={run: start > epoch for run, epoch in exits.items()})
    controllers = []
    for pid in state['controller_pids'][:4]:
        try:
            row = process(pid)
            command = (Path('/proc') / str(pid) / 'cmdline').read_bytes().decode(errors='replace')
            row['known_entry'] = 'run_dispatch_nightly.py' if 'run_dispatch_nightly.py' in command else 'flash-regression controller'
            row['contains_failed_run'] = any(run in command for run in RUN_IDS)
            controllers.append(row)
        except (OSError, ValueError, IndexError) as error:
            controllers.append(dict(pid=pid, query_error=type(error).__name__))
    pids = sorted({pid for card in state['cards'] for pid in card['pids']})
    rows = []
    for pid in pids[:64]:
        try:
            row = process(pid)
            ancestors, parent = [], row['parent_pid']
            for _ in range(16):
                if parent <= 1 or parent in ancestors:
                    break
                ancestors.append(parent)
                parent = process(parent)['parent_pid']
            row['known_controller_in_ancestry'] = any(c['pid'] in ancestors for c in controllers)
            rows.append(row)
        except (OSError, ValueError, IndexError) as error:
            rows.append(dict(pid=pid, query_error=type(error).__name__))
    report = dict(host=HOST, purpose='current controller identity and exit143 CPU semantics',
        npu_workloads_started=False, all_idle=state['all_idle'],
        controller_scan_uncertain=state['controller_scan_uncertain'], controllers=controllers,
        device_process_count=len(pids), device_process_query_errors=sum('query_error' in row for row in rows),
        process_counts_starting_after_result={run: sum(row.get('starts_after_window_result', {}).get(run) is True for row in rows) for run in RUN_IDS},
        device_processes_with_controller_ancestor=sum(row.get('known_controller_in_ancestry') is True for row in rows),
        device_process_samples=rows[:2], cpu_tool_test_run=False)
    if HOST == '7.248.102.57':
        helpers = types.ModuleType('helpers')
        exec(compile(COMMON, 'verified-runtime-helper', 'exec'), helpers.__dict__)
        helpers.HOST = HOST
        helpers.IMAGE_INFO = Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/images/rootfs-verified32.json')
        execute, image = helpers.runtime()
        assert image == 'sha256:6894d9e1a4ddcaf28a062520d74e289a8d85d0aebf0f5d76ed5431418b754b2e'
        version = subprocess.run(execute + ['/usr/bin/timeout', '--version'],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=10)
        assert version.returncode == 0 and version.stdout.startswith('timeout ')
        test = subprocess.run(execute + ['/usr/bin/timeout', '-k', '1s', '1s', '/bin/sleep', '3'],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=10)
        # 只终止本次创建的短sleep；即使外层异常，该sleep也会自行在3秒内退出。
        report.update(cpu_tool_test_run=True, cpu_tool_test_mutation='created own short sleep; timeout only targets that sleep',
            timeout_version=version.stdout.splitlines()[0][:100], cpu_timeout_exit_code=test.returncode,
            cpu_timeout_stdout_bytes=len(test.stdout.encode()), cpu_timeout_stderr_bytes=len(test.stderr.encode()))
        assert test.returncode != 0, 'CPU timeout test unexpectedly succeeded'
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
