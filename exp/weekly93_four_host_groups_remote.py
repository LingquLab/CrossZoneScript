"""双机阶段通过后串行验证前四台、后四台；未全部通过不进入八机。"""
import datetime
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
GROUPS = [('1234', ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168']),
          ('5678', ['141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208'])]


def validate_two_host_stage(root):
    receipts = []
    for pair, hosts in [('12', GROUPS[0][1][:2]), ('34', GROUPS[0][1][2:]),
                        ('56', GROUPS[1][1][:2]), ('78', GROUPS[1][1][2:])]:
        suffix = '-port-range' if pair == '34' else '-retry1'
        path = root / ('run/scripts/weekly93-ep16-business-pair' + pair + '-result' + suffix + '.json')
        row = json.loads(path.read_text())
        assert row['hosts'] == hosts and row['status'] == 'passed', 'required_two_host_pair_not_passed'
        assert row['ranks_reported'] == row['ranks_passed'] == row['cleanup_completed'] == 16
        assert row['all_16_devices_idle_after'] and row['rank_stages'] == ['completed']
        assert row['context']['ep'] == 16 and row['context']['iterations'] == 2 and row['measured_pair_samples'] == 64
        assert row['cann_root'] == '/home/c00996840/pkg/cann-9.3.0'
        assert row['backend_binary_sha256'] == '7d06b6240eca432f52ac3a4a6c345e7ab762d4d7de7a36b0710b70f53097d748'
        assert row['clock_binary_sha256'] == '3854f42483d1a05ba8f11af5378af52ed4863ca91a68593e13cc2a5197c17b25'
        if pair == '34':
            assert row['hccl_npu_socket_port_range'] == '31000-31127'
        receipts.append(dict(pair=pair, hosts=hosts, run_id=row['run_id'], receipt=str(path)))
    return receipts


def summarize_group(group, hosts, row, exit_code):
    assert row['hosts'] == hosts, 'four_host_group_identity_mismatch'
    passed = (exit_code == 0 and row['status'] == 'passed' and row.get('ranks_reported') == row.get('ranks_passed') == 32
        and row.get('cleanup_completed') == 32 and row.get('all_32_devices_idle_after') is True
        and row.get('rank_stages') == ['completed'] and row.get('measured_pair_samples') == 128)
    if passed:
        assert row['context']['ep'] == 32 and row['context']['total_bs'] == 128 and row['context']['experts'] == 192
        assert row['hccl_npu_socket_port_range'] == '31000-31127'
    result = {key:row[key] for key in ('run_id', 'tests_started', 'npu_tests_run', 'ranks_reported', 'ranks_passed',
        'cleanup_completed', 'all_32_devices_idle_after', 'rank_stages', 'failed_stage', 'reason', 'error_excerpt', 'log_dir',
        'hccl_npu_socket_port_range', 'preflight') if key in row}
    result.update(group=group, hosts=hosts, status='passed' if passed else 'failed', exit_code=exit_code)
    return result


def main():
    folder = ROOT / 'run/scripts' / ('weekly93-two-four-host-groups-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    folder.mkdir()
    receipt = ROOT / 'run/scripts/weekly93-two-four-host-groups-result.json'
    report = dict(status='running', phase='weekly93_two_four_host_groups', groups=[], log_dir=str(folder), blue_hosts_used=False)
    claimed = False
    def checkpoint():
        (folder / 'controller-result.json').write_text(json.dumps(report, indent=2))
        if claimed:
            receipt.write_text(json.dumps(report, indent=2))
    try:
        report['two_host_prerequisites'] = validate_two_host_stage(ROOT)
        with receipt.open('x') as stream:
            stream.write(json.dumps(report))
        claimed = True
        for group, hosts in GROUPS:
            report['current_group'] = group
            checkpoint()
            source = 'BUSINESS_FOUR_HOSTS=' + repr(group) + '\n' + GROUP_SOURCE
            with (folder / ('group-' + group + '.log')).open('xb') as log:
                p = subprocess.run(['python3', '-B', '-'], input=source.encode(), stdout=subprocess.PIPE, stderr=log, timeout=1800)
                log.write(p.stdout)
            row = json.loads(p.stdout)
            (folder / ('group-' + group + '-result.json')).write_text(json.dumps(row, indent=2))
            report['groups'].append(summarize_group(group, hosts, row, p.returncode))
            checkpoint()
        report['status'] = 'passed' if all(row['status'] == 'passed' for row in report['groups']) else 'failed'
        if report['status'] == 'failed':
            report['reason'] = 'one_or_more_four_host_groups_failed_or_not_run'
    except Exception as exc:
        report.update(status='failed', error_type=type(exc).__name__,
            reason='four_host_receipt_exists_no_replay' if isinstance(exc, FileExistsError) else 'read_saved_four_host_group_log',
            controller_completion_unconfirmed=isinstance(exc, subprocess.TimeoutExpired))
    report['all_two_four_host_groups_passed'] = report['status'] == 'passed' and len(report['groups']) == 2
    checkpoint()
    print(json.dumps(report))
    return 0 if report['all_two_four_host_groups_passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
