"""不重跑 EP64，核对原始样本汇总、清理回执与结束后占用归属。"""
import concurrent.futures
import datetime
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
RUN_ID = 'dispatch-ab-ep64-weekly93-20261205_121513'
HOSTS = ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168',
         '141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208']


def main():
    prior = json.loads((ROOT / 'run/scripts/dispatch-ab-ep64-weekly93-port-range-result.json').read_text())
    assert prior['run_id'] == RUN_ID and prior['status'] == 'failed' and prior['hosts'] == HOSTS
    assert prior['postflight_note'] == 'occupancy_not_confirmed_idle' and 'failed_stage' not in prior
    assert prior['ranks_reported'] == prior['ranks_passed'] == prior['cleanup_completed'] == 64
    assert prior['rank_stages'] == ['completed'] and prior['hccl_npu_socket_port_range'] == '31000-31127'
    folder = ROOT / 'run/scripts' / ('weekly93-ep64-saved-validation-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    def one(pair):
        index, host = pair
        source = 'NODE_INDEX=' + repr(index) + '\nOCCUPANT_SOURCE=' + repr(OCCUPANT_SOURCE) + '\n' + NODE_SOURCE
        argv = ['python3', '-B', '-'] if index == 0 else [
            'ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host, 'python3 -B -']
        with (folder / (host + '.log')).open('xb') as log:
            try:
                p = subprocess.run(argv, input=source.encode(), stdout=subprocess.PIPE, stderr=log, timeout=90)
                log.write(p.stdout)
                row = json.loads(p.stdout)
                row.update(host=host, exit_code=p.returncode)
                if p.returncode:
                    row['status'] = 'failed'
                return row
            except Exception as exc:
                return dict(status='failed', host=host, inspection_complete=False, error_type=type(exc).__name__)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        details = list(pool.map(one, enumerate(HOSTS)))
    assert all(r['status'] == 'passed' and r['inspection_complete'] for r in details), 'node_saved_validation_incomplete'
    ranks = [rank for row in details for rank in row['ranks']]
    rebuilt = aggregate_dispatch(ranks, world=64, iterations=20)
    saved = json.loads((Path(prior['log_dir']) / 'metrics.json').read_text())
    assert json.loads(json.dumps(rebuilt)) == saved, 'saved_aggregate_differs_from_rank_samples'
    assert rebuilt['context']['warmup'] == 3 and rebuilt['measured_pair_samples'] == 2560
    selected = {mode:{key:value for key,value in fields.items() if key in (
        'dispatch_kernel_us', 'combine_kernel_us', 'pair_kernel_sum_us', 'pair_complete_api_sum_us')}
        for mode,fields in rebuilt['metrics'].items()}
    report = dict(status='passed', phase='validate_completed_ep64_saved_evidence', read_only=True, run_id=RUN_ID,
        original_controller_status=prior['status'], original_postflight_note=prior['postflight_note'],
        original_all_64_devices_idle_after=prior['all_64_devices_idle_after'],
        original_postflight=[{k:r[k] for k in ('host', 'status', 'safe_to_use', 'devices') if k in r} for r in prior['postflight']],
        business_correctness_passed=True, ranks_passed=64, cleanup_completed=64, original_samples_revalidated=True,
        measured_pair_samples=rebuilt['measured_pair_samples'], samples_per_mode=rebuilt['samples_per_mode'],
        metrics=selected, context=rebuilt['context'], performance_scope=prior['performance_scope'],
        metrics_file=prior['metrics_file'], hosts=[{k:v for k,v in row.items() if k != 'ranks'} for row in details],
        current_all_64_devices_idle=all(not r['nonidle_devices'] for r in details),
        current_busy_hosts_all_unrelated=all(not r['nonidle_devices'] or r['current_busy_all_unrelated'] for r in details),
        tests_restarted=False, processes_terminated=False, blue_hosts_used=False, log_dir=str(folder))
    (folder / 'result.json').write_text(json.dumps(report, indent=2))
    (ROOT / 'run/scripts/weekly93-ep64-completed-validation-result.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))


if __name__ == '__main__':
    main()
