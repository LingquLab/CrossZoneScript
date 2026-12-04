"""只读检查四组双机启动失败；不重启或清理任何设备任务。"""
import concurrent.futures
import datetime
import json
from pathlib import Path
import re
import subprocess


def main():
    root = Path('/home/c00996840/ai/exp')
    prior = json.loads((root / 'run/scripts/weekly93-four-pair-business-result.json').read_text())
    assert prior['status'] == 'failed' and prior['pairs_completed'] == 4
    assert [row['pair'] for row in prior['pairs']] == ['12', '34', '56', '78']
    expected = {'12':['141.61.54.180', '141.61.54.176'], '34':['141.61.54.172', '141.61.54.168'],
                '56':['141.61.54.220', '141.61.54.216'], '78':['141.61.54.212', '141.61.54.208']}
    for row in prior['pairs']:
        assert row['hosts'] == expected[row['pair']]
        assert re.fullmatch('dispatch-ab-ep64-weekly93-business16-pair' + row['pair'] + '-[0-9_]+', row['run_id'])
    folder = root / 'run/scripts' / ('weekly93-pair-launch-inspection-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    targets = [(row['pair'], host, row['run_id']) for row in prior['pairs'] for host in row['hosts']]
    def one(target):
        label, host, run_id = target
        source = 'RUN_ID=' + repr(run_id) + '\nOCCUPANT_SOURCE=' + repr(OCCUPANT_SOURCE) + '\n' + NODE_SOURCE
        argv = ['python3', '-B', '-'] if host == '141.61.54.180' else [
            'ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host, 'python3 -B -']
        with (folder / (host + '.log')).open('xb') as log:
            try:
                p = subprocess.run(argv, input=source.encode(), stdout=subprocess.PIPE, stderr=log, timeout=75)
                log.write(p.stdout)
                row = json.loads(p.stdout)
                row.update(pair=label, host=host, exit_code=p.returncode)
                if p.returncode:
                    row['status'] = 'failed'
                return row
            except Exception as exc:
                return dict(pair=label, host=host, status='failed', inspection_complete=False, error_type=type(exc).__name__)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hosts = list(pool.map(one, targets))
    complete = all(row['status'] == 'passed' and row['inspection_complete'] for row in hosts)
    never_started = complete and all(not row['torchrun_started'] and row['ranks_reported'] == 0
        and not row['live_owned_pids'] and not row['process_identity_unknown'] and row['forced_kill'] is False for row in hosts)
    report = dict(status='passed' if complete else 'failed', phase='inspect_four_pair_launch_failures',
        read_only=True, inspection_complete=complete, all_pairs_workers_never_started=never_started,
        hosts=hosts, original_batch_log_dir=prior['log_dir'], log_dir=str(folder),
        tests_restarted=False, processes_terminated=False, blue_hosts_used=False)
    (folder / 'result.json').write_text(json.dumps(report, indent=2))
    (root / 'run/scripts/weekly93-four-pair-business-inspection-result.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
