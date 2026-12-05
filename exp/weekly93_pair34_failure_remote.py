"""只读查询第二轮 3/4 双机失败的节点回执和有界 torchrun 首错。"""
import concurrent.futures
import datetime
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
CHANNEL_FAILURE = globals().get('CHANNEL_FAILURE', False)
RUN_ID = ('dispatch-ab-ep64-weekly93-business16-pair34-20261205_114006' if CHANNEL_FAILURE
          else 'dispatch-ab-ep64-weekly93-business16-pair34-20261205_111303')
HOSTS = ['141.61.54.172', '141.61.54.168']


def main():
    prior = json.loads((ROOT / ('run/scripts/weekly93-ep16-business-pair34-result-retry4.json' if CHANNEL_FAILURE
                               else 'run/scripts/weekly93-ep16-business-pair34-result-retry1.json')).read_text())
    assert prior['run_id'] == RUN_ID and prior['hosts'] == HOSTS and prior['status'] == 'failed'
    assert prior['ranks_reported'] == (16 if CHANNEL_FAILURE else 0) and prior['failed_stage'] == 'collect_and_aggregate'
    if CHANNEL_FAILURE:
        assert prior['rank_stages'] == ['init_communication_groups']
    folder = ROOT / 'run/scripts' / ('weekly93-pair34-failure-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    def one(host):
        source = 'RUN_ID=' + repr(RUN_ID) + '\nREAD_TORCHRUN_ERRORS=True\nOCCUPANT_SOURCE=' + repr(OCCUPANT_SOURCE) + '\n' + NODE_SOURCE
        if CHANNEL_FAILURE:
            source = 'CHANNEL_FAILURE=True\n' + source
        if globals().get('PORT_DETAILS_ONLY', False):
            source = 'PORT_DETAILS_ONLY=True\n' + source
        with (folder / (host + '.log')).open('xb') as log:
            try:
                p = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                    'root@' + host, 'python3 -B -'], input=source.encode(), stdout=subprocess.PIPE, stderr=log, timeout=75)
                log.write(p.stdout)
                row = json.loads(p.stdout)
                row.update(host=host, exit_code=p.returncode)
                if p.returncode:
                    row['status'] = 'failed'
                return row
            except Exception as exc:
                return dict(status='failed', host=host, inspection_complete=False, error_type=type(exc).__name__)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(one, HOSTS))
    complete = all(row['status'] == 'passed' for row in hosts)
    report = dict(status='passed' if complete else 'failed', inspection_complete=complete, read_only=True,
        run_id=RUN_ID, hosts=hosts, failed_nodes=prior.get('failed_nodes', []),
        tests_restarted=False, processes_terminated=False, blue_hosts_used=False, log_dir=str(folder))
    (folder / 'result.json').write_text(json.dumps(report, indent=2))
    filename = 'weekly93-pair34-channel-inspection-result.json' if CHANNEL_FAILURE else 'weekly93-pair34-failure-inspection-result.json'
    if globals().get('PORT_DETAILS_ONLY', False):
        filename = 'weekly93-pair34-port-inspection-result.json'
    (ROOT / 'run/scripts' / filename).write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
