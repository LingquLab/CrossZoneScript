"""不重跑测试，恢复因 run_id 采集接口不匹配而漏报的两机 EP16 结果。"""
import concurrent.futures
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
HOSTS = ['141.61.54.220', '141.61.54.216']


def main():
    prior = json.loads((ROOT / 'run/scripts/weekly93-ep16-collective-result.json').read_text())
    run_id = 'dispatch-ab-ep64-weekly93-collective16-20261205_024735'
    assert prior['run_id'] == run_id and prior['status'] == 'failed' and prior['reason'] == 'result_collection_failed'
    assert prior['hosts'] == HOSTS and prior['all_16_devices_idle_after']
    folder = Path(prior['log_dir'])
    collected = json.loads((folder / 'rank-metrics-collection.json').read_text())
    assert len(collected) == 2 and all(row['error_type'] == 'KeyError' for row in collected)
    assert len(prior['nodes']) == 2 and all(row['status'] == 'passed' and row['torchrun_exit_code'] == 0 for row in prior['nodes'])
    def one(pair):
        index, host = pair
        source = ('NODE_INDEX=' + repr(index) + '\nSTATUS_SOURCE=' + repr(STATUS_SOURCE) + '\n' + VALIDATOR_SOURCE + '\n' + NODE_SOURCE)
        with (folder / ('recover-' + host + '.log')).open('wb') as log:
            try:
                p = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                    'root@' + host, 'python3 -B -'], input=source.encode(), stdout=subprocess.PIPE, stderr=log, timeout=100)
                log.write(p.stdout)
                row = json.loads(p.stdout)
                row.update(host=host, exit_code=p.returncode)
                if p.returncode:
                    row['status'] = 'failed'
                return row
            except Exception as exc:
                return dict(status='failed', host=host, error_type=type(exc).__name__, reason='read_saved_recovery_log')
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(one, enumerate(HOSTS)))
    passed = all(row['status'] == 'passed' for row in hosts)
    report = dict(status='passed' if passed else 'failed', phase='recover_saved_weekly93_collective16', read_only=True,
        run_id=run_id, original_controller_status=prior['status'], original_failure='collector_missing_run_id',
        hosts=hosts, recovered_collective_passed=passed, ranks_passed=sum(row.get('ranks_passed', 0) for row in hosts),
        cleanup_completed=sum(row.get('cleanup_completed', 0) for row in hosts),
        all_16_devices_idle_after_original_probe=prior['all_16_devices_idle_after'],
        tests_restarted=False, processes_terminated=False, blue_hosts_used=False, log_dir=str(folder))
    (folder / 'recovered-collective-validation.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
