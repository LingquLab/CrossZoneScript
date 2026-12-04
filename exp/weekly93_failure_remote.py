"""在八机读取同一次 EP64 的首错及清理证据；不重启用例。"""
import concurrent.futures
import datetime
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
HOSTS = ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168',
         '141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208']


def main():
    provenance = globals().get('AICPU_PROVENANCE', False)
    prior = json.loads((ROOT / 'run/scripts/dispatch-ab-ep64-weekly93-result.json').read_text())
    assert prior['run_id'] == 'dispatch-ab-ep64-weekly93-20261205_021739' and prior['status'] == 'failed'
    assert prior['ranks_reported'] == 64 and prior['rank_stages'] == ['construct_ep_buffer']
    folder = ROOT / 'run/scripts' / (('weekly93-aicpu-provenance-' if provenance else 'weekly93-ep64-failure-') + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    def one(host):
        argv = ['python3', '-B', '-'] if host == HOSTS[0] else [
            'ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host, 'python3 -B -']
        with (folder / (host + '.log')).open('xb') as log:
            try:
                prefix = 'RUN_ID=' + repr(prior['run_id']) + '\n'
                if provenance:
                    prefix += 'AICPU_PROVENANCE=True\nFOCUS_RANK=' + repr({'141.61.54.180':5, '141.61.54.176':11, '141.61.54.220':32}[host]) + '\n'
                    if globals().get('AICPU_PACKAGE_DETAILS', False):
                        prefix += 'AICPU_PACKAGE_DETAILS=True\n'
                    if globals().get('AICPU_LOADER_DETAILS', False):
                        prefix += 'AICPU_LOADER_DETAILS=True\n'
                p = subprocess.run(argv, input=(prefix + NODE_SOURCE).encode(),
                                   stdout=subprocess.PIPE, stderr=log, timeout=130)
                log.write(p.stdout)
                data = json.loads(p.stdout)
                data.update(host=host, exit_code=p.returncode)
                if p.returncode:
                    data['status'] = 'failed'
                return data
            except Exception as exc:
                return dict(status='failed', host=host, inspection_complete=False, error_type=type(exc).__name__)
    targets = ['141.61.54.180', '141.61.54.176', '141.61.54.220'] if provenance else HOSTS
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        details = list(pool.map(one, targets))
    (folder / 'full-results.json').write_text(json.dumps(details, indent=2))
    summaries = []
    for row in details:
        states = row.get('current_occupants', [])
        active = {p['pid']:p for d in states for p in d['processes']}
        messages = []
        for error in row.get('first_errors', []):
            message = error['message'][:380]
            if message not in [r['message'] for r in messages]:
                messages.append(dict(rank=error['rank'], kind=error['kind'], message=message))
            if len(messages) >= 3:
                break
        summaries.append(dict(host=row['host'], inspection_complete=row.get('inspection_complete', False),
            same_library_maps_all_ranks=row.get('same_library_maps_all_ranks'), runtime_libraries_all_weekly=row.get('runtime_libraries_all_weekly'),
            library_maps_fingerprint=hashlib.sha256(json.dumps(row.get('loaded_libraries', []), sort_keys=True).encode()).hexdigest(),
            live_owned_recorded_pids=[p['pid'] for p in row.get('recorded_processes', []) if p['process_present'] and p.get('belongs_to_this_run') is True],
            cleanup_completed=sum(r.get('cleanup_completed') is True for r in row.get('ranks', [])),
            cleanup_samples=[dict(rank=r['rank'], cleanup=r['cleanup']) for r in row.get('ranks', [])[:1]],
            nonidle_devices=[d['device'] for d in states if d['state'] != 'idle'],
            occupant_names=sorted({p.get('process_name', 'unavailable') for p in active.values()}),
            owned_occupant_pids=[p['pid'] for p in active.values() if p.get('belongs_to_this_run') is True],
            logs_scanned=len(row.get('logs_scanned', [])), first_errors=messages,
            node_forced_kill=row.get('node_result', {}).get('forced_kill'), driver_version=row.get('driver_version')))
        if provenance:
            summaries[-1].update({key:row.get(key) for key in ('sdk_metadata', 'board_versions', 'device_mapping',
                'current_ssh_environment_only', 'aicpu_kernel_candidates', 'kernel_search_limit_reached')})
            contexts = row.get('aicpu_context', [])
            host = [r for r in contexts if r['kind'] == 'host'][:8]
            device = [r for r in contexts if r['kind'] == 'device'][:8]
            summaries[-1]['aicpu_context'] = [dict(kind=r['kind'], message=r['message'][:400]) for r in host + device]
            if globals().get('AICPU_PACKAGE_DETAILS', False):
                summaries[-1]['aicpu_packages'] = row.get('aicpu_packages')
            if globals().get('AICPU_LOADER_DETAILS', False):
                summaries[-1]['kernel_search_roots'] = row.get('kernel_search_roots')
                summaries[-1]['loader_context'] = [dict(kind=r['kind'], file=r['file'], message=r['message'])
                    for kind in ('host', 'device') for r in [c for c in contexts if c['kind'] == kind][:8]]
                summaries[-1]['device_binary_identity_established'] = False
                for key in ('sdk_metadata', 'board_versions', 'device_mapping', 'current_ssh_environment_only', 'aicpu_context'):
                    summaries[-1].pop(key, None)
    complete = all(row['status'] == 'passed' for row in details)
    report = dict(status='passed' if complete else 'failed', inspection_complete=complete, read_only=True,
        run_id=prior['run_id'], log_dir=str(folder), hosts=summaries, blue_hosts_used=False,
        npu_tests_restarted=False, processes_terminated=False)
    (folder / 'summary.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
