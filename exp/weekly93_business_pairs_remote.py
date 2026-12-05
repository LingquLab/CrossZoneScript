"""按固定八机顺序串行执行四组独立双机业务短测，保存各组原始回执。"""
import datetime
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
PAIRS = [('12', ['141.61.54.180', '141.61.54.176']),
         ('34', ['141.61.54.172', '141.61.54.168']),
         ('56', ['141.61.54.220', '141.61.54.216']),
         ('78', ['141.61.54.212', '141.61.54.208'])]


def summarize_pair(label, hosts, row, exit_code):
    assert row['hosts'] == hosts, 'pair_host_identity_mismatch'
    passed = (exit_code == 0 and row['status'] == 'passed' and row.get('tests_started') is True
        and row.get('npu_tests_run') is True and row.get('ranks_reported') == row.get('ranks_passed') == 16
        and row.get('cleanup_completed') == 16 and row.get('all_16_devices_idle_after') is True
        and row.get('rank_stages') == ['completed'] and row.get('measured_pair_samples') == 64)
    if passed:
        context = row['context']
        assert all(context[key] == value for key, value in dict(ep=16, total_bs=64, hidden=5120,
            experts=96, topk=6, warmup=1, iterations=2, profiler_enabled=True).items()), 'pair_context_mismatch'
        assert row['cann_root'] == '/home/c00996840/pkg/cann-9.3.0'
    summary = {key:row[key] for key in ('run_id', 'tests_started', 'npu_tests_run', 'ranks_reported',
        'ranks_passed', 'cleanup_completed', 'rank_stages', 'all_16_devices_idle_after', 'failed_stage',
        'reason', 'error_excerpt', 'log_dir', 'preflight') if key in row}
    summary.update(pair=label, hosts=hosts, status='passed' if passed else 'failed', exit_code=exit_code)
    if not row.get('tests_started') and row.get('reason') == 'devices_busy_or_unknown_no_test_started':
        summary['outcome'] = 'not_run_busy_or_unknown'
    else:
        summary['outcome'] = 'passed' if passed else 'failed_or_incomplete'
    return summary


def main():
    folder = ROOT / 'run/scripts' / ('weekly93-four-pair-business-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    folder.mkdir()
    receipt = ROOT / 'run/scripts/weekly93-four-pair-business-result.json'
    retry = globals().get('RETRY_UNSTARTED_PAIRS', False)
    if retry:
        receipt = ROOT / 'run/scripts/weekly93-four-pair-business-retry1-result.json'
    report = dict(status='running', phase='weekly93_four_pair_business_smoke', pairs=[], log_dir=str(folder),
        blue_hosts_used=False, context=dict(ep_per_pair=16, total_bs_per_pair=64, hidden=5120,
            experts=96, topk=6, warmup=1, iterations_per_mode=2, ffn_executed=False),
        execution_order=[label for label, _ in PAIRS])
    claimed = False
    def checkpoint():
        (folder / 'controller-result.json').write_text(json.dumps(report, indent=2))
        if claimed:
            receipt.write_text(json.dumps(report, indent=2))
    try:
        if retry:
            prior = json.loads((ROOT / 'run/scripts/weekly93-four-pair-business-result.json').read_text())
            checked = json.loads((ROOT / 'run/scripts/weekly93-four-pair-business-inspection-result.json').read_text())
            assert prior['status'] == 'failed' and prior['pairs_completed'] == 4
            assert checked['status'] == 'passed' and checked['all_pairs_workers_never_started'] is True
            assert checked['original_batch_log_dir'] == prior['log_dir']
            assert len(checked['hosts']) == 8
            for label, hosts in PAIRS:
                previous = [row for row in prior['pairs'] if row['pair'] == label]
                assert len(previous) == 1 and previous[0]['hosts'] == hosts
                assert previous[0]['npu_tests_run'] is False
                rows = [row for row in checked['hosts'] if row['pair'] == label]
                assert {row['host'] for row in rows} == set(hosts) and len(rows) == 2
                assert all(row['run_id'] == previous[0]['run_id'] and row['torchrun_started'] is False
                    and row['ranks_reported'] == 0 and not row['live_owned_pids']
                    and not row['process_identity_unknown'] and row['forced_kill'] is False for row in rows)
            report['previous_batch_log_dir'] = prior['log_dir']
        # 批次和各组都保留独立回执；已有或状态不明的批次不自动重放。
        with receipt.open('x') as stream:
            stream.write(json.dumps(report))
        claimed = True
        for label, hosts in PAIRS:
            report['current_pair'] = label
            checkpoint()
            source = 'BUSINESS_PAIR=' + repr(label) + '\n' + PAIR_SOURCE
            if retry:
                source = 'RETRY_UNSTARTED_PAIRS=True\n' + source
            with (folder / ('pair-' + label + '.log')).open('xb') as log:
                p = subprocess.run(['python3', '-B', '-'], input=source.encode(),
                    stdout=subprocess.PIPE, stderr=log, timeout=1200)
                log.write(p.stdout)
            row = json.loads(p.stdout)
            (folder / ('pair-' + label + '-result.json')).write_text(json.dumps(row, indent=2))
            report['pairs'].append(summarize_pair(label, hosts, row, p.returncode))
            checkpoint()
        report['status'] = 'passed' if all(row['status'] == 'passed' for row in report['pairs']) else 'failed'
        if report['status'] == 'failed':
            report['reason'] = 'one_or_more_pairs_failed_or_not_run'
    except Exception as exc:
        report.update(status='failed', error_type=type(exc).__name__,
            reason='batch_receipt_exists_no_replay' if isinstance(exc, FileExistsError) else 'read_saved_pair_batch_log',
            controller_completion_unconfirmed=isinstance(exc, subprocess.TimeoutExpired))
    report['pairs_completed'] = len(report['pairs'])
    report['pairs_passed'] = sum(row['status'] == 'passed' for row in report['pairs'])
    report['all_four_pairs_passed'] = report['status'] == 'passed' and report['pairs_completed'] == 4
    checkpoint()
    print(json.dumps(report))
    return 0 if report['all_four_pairs_passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
