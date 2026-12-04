"""检查八机新 CANN，按占用补验 220，并运行 180 八卡 smoke；不启动 EP64。"""
import concurrent.futures
import datetime
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
CANN = Path('/home/c00996840/pkg/cann-9.3.0')
HOSTS = ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168',
         '141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208']


def main():
    run_id = 'weekly93-debug-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    folder = ROOT / 'run/scripts' / run_id
    folder.mkdir()
    report = dict(status='failed', phase='weekly93_cluster_check_and_smoke8', run_id=run_id,
        log_dir=str(folder), cann_root=str(CANN), blue_hosts_used=False, ep64_started=False,
        arcvexa_tests_restarted=False)
    receipt = ROOT / 'run/scripts/weekly93-debug-result.json'
    resume = globals().get('RESUME_WEEKLY93_DEBUG', False)
    if resume:
        prior = json.loads(receipt.read_text())
        assert prior['status'] == 'failed' and prior['reason'] == '220_collective_not_validated'
        assert prior['collective_220']['status'] == 'not_run'
        assert prior['smoke8']['failed_stage'] == 'final_launch_occupancy' and prior['smoke8']['tests_started'] is False
        (folder / 'previous-attempt.json').write_bytes(receipt.read_bytes())
        report['resumed_from'] = prior['run_id']
    else:
        assert not receipt.exists(), 'prior_debug_requires_inspection'

    def execute(host, source, label, timeout):
        argv = ['python3', '-B', '-']
        if host != HOSTS[0]:
            argv = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                '-o', 'StrictHostKeyChecking=accept-new', 'root@' + host, shlex.join(argv)]
        with (folder / (label + '-' + host + '.log')).open('xb') as log:
            try:
                p = subprocess.run(argv, input=source.encode(), stdout=subprocess.PIPE, stderr=log, timeout=timeout)
                log.write(p.stdout)
                data = json.loads(p.stdout)
                data.update(host=host, exit_code=p.returncode)
                if p.returncode:
                    data['status'] = 'failed'
                return data
            except Exception as exc:
                return dict(status='failed', host=host, error_type=type(exc).__name__, reason='read_saved_' + label + '_log')

    reference = json.loads((ROOT / 'run/scripts/weekly93-install180-result.json').read_text())
    assert reference['status'] == 'passed' and reference['cann_root'] == str(CANN)
    node_check = r'''
import hashlib,json,subprocess
from pathlib import Path
root=Path('/home/c00996840/ai/exp')
cann=Path('/home/c00996840/pkg/cann-9.3.0')
try:
 install=json.loads((root/'run/scripts'/INSTALL_RECEIPT).read_text())
 assert install['status']=='passed' and install['cann_root']==str(cann)
 hashes={name:hashlib.sha256((cann/name).read_bytes()).hexdigest() for name in REFERENCE_HASHES}
 assert hashes==REFERENCE_HASHES==install['key_files_sha256'],'installed_sdk_changed'
 prior=json.loads((root/'run/scripts/weekly93-collective-probe-result.json').read_text())
 inventory=dict(version=1,defaults=dict(devices=list(range(8)),probe_timeout_seconds=12),environments=[dict(name='weekly93-green-local',ssh='local')])
 p=subprocess.run(['python3','-B','-c',STATUS_SOURCE,'-'],input=json.dumps(inventory).encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
 row=json.loads(p.stdout)
 devices=[d for e in row['environments'] for d in e['devices']]
 assert {d['id'] for d in devices}==set(range(8)),'incomplete_occupancy_inventory'
 print(json.dumps(dict(status='passed',sdk_matches_180=True,safe_to_use=p.returncode==0 and row.get('safe_to_use') is True,
  devices=devices,prior_collective_status=prior['status'],prior_collective_reason=prior.get('reason'),
  prior_collective_ran=prior['npu_tests_run'],prior_collective_probe_count=len(prior['probe_results']))))
except Exception as exc:
 print(json.dumps(dict(status='failed',error_type=type(exc).__name__,reason=str(exc)[:140] if isinstance(exc,AssertionError) else 'read_node_check_log')))
 raise SystemExit(1)
'''
    def check(host):
        install_name = 'weekly93-install180-result.json' if host == HOSTS[0] else 'weekly93-install-node-result.json'
        prefix = ('INSTALL_RECEIPT=' + repr(install_name) + '\nREFERENCE_HASHES=' + repr(reference['key_files_sha256'])
            + '\nSTATUS_SOURCE=' + repr(STATUS_SOURCE) + '\n')
        return execute(host, prefix + node_check, 'inventory', 100)

    stage = 'cluster_inventory'
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            report['inventory'] = list(pool.map(check, HOSTS))
        assert all(r['status'] == 'passed' for r in report['inventory']), 'cluster_inventory_failed'
        stage = 'recover_220_collective'
        node = next(r for r in report['inventory'] if r['host'] == '141.61.54.220')
        if node['prior_collective_status'] == 'passed':
            report['collective_220'] = dict(status='passed', reused_saved_pass=True, npu_tests_run=False)
        elif all(d['state'] == 'idle' for d in node['devices'] if d['id'] in (0, 1)):
            assert not node['prior_collective_ran'] and node['prior_collective_probe_count'] == 0, '220_prior_test_effects_require_inspection'
            prefix = ('WEEKLY93_MODE=True\nWEEKLY_NODE_MODE=True\nWORKER_SOURCE=' + repr(COLLECTIVE_WORKER_SOURCE)
                + '\nSTATUS_SOURCE=' + repr(STATUS_SOURCE) + '\n')
            archive_prior = (
                'from pathlib import Path\nimport json\n'
                'saved=Path("/home/c00996840/ai/exp/run/scripts/weekly93-collective-probe-result.json")\n'
                'prior=json.loads(saved.read_text())\n'
                'assert prior["status"]=="failed" and not prior["npu_tests_run"] and not prior["probe_results"]\n'
                'archived=saved.with_name("weekly93-collective-probe-before-' + run_id + '.json")\n'
                'assert not archived.exists()\nsaved.rename(archived)\n')
            report['collective_220'] = execute('141.61.54.220', archive_prior + prefix + COLLECTIVE_SOURCE, 'collective220', 900)
        else:
            report['collective_220'] = dict(status='not_run', reason='devices_0_1_busy_or_unknown', npu_tests_run=False)
        stage = 'weekly93_smoke8'
        # 180 的 smoke 不依赖其他节点占用；220 未就绪时仍可诊断单机数据路径。
        report['smoke8'] = execute(HOSTS[0], 'WEEKLY93_MODE=True\nRESUME_WEEKLY93_SMOKE=' + repr(resume) + '\nWORKER_SOURCE=' + repr(WORKER_SOURCE)
            + '\nPROFILE_SOURCE=' + repr(PROFILE_SOURCE) + '\nSTATUS_SOURCE=' + repr(STATUS_SOURCE)
            + '\n' + SMOKE_SOURCE, 'smoke8', 1320)
        smoke = report['smoke8']
        if smoke['status'] != 'passed':
            stage = 'inspect_smoke_first_errors'
            # 只扫描本轮 rank PID 对应日志；短错误摘要可跨区，完整日志留在绿区。
            output_text = smoke.get('output')
            if output_text:
                output = Path(output_text)
                assert output.parent == ROOT / 'run' and output.name.startswith('dispatch-ab-smoke8-weekly93-')
                errors = []
                for saved in sorted(output.glob('rank-*.json'))[:8]:
                    rank = json.loads(saved.read_text())
                    pid = rank.get('pid')
                    if not isinstance(pid, int):
                        continue
                    for logroot in (Path('/root/ascend/log/debug/plog'), Path('/root/ascend/log/run/plog'),
                                    Path('/root/ascend/log/debug/device-' + str(rank['local_rank'])),
                                    Path('/root/ascend/log/run/device-' + str(rank['local_rank']))):
                        for path in sorted(logroot.glob('*-' + str(pid) + '_*'))[-2:]:
                            if not path.is_file():
                                continue
                            with path.open('rb') as stream:
                                stream.seek(max(0, path.stat().st_size - 2097152))
                                lines = stream.read(2097152).decode(errors='replace').splitlines()
                            selected = [line[:400] for line in lines if '[ERROR]' in line
                                and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
                            errors.extend(dict(rank=rank['rank'], log=path.name, message=line) for line in selected[:2])
                report['first_errors'] = errors[:6]
        stage = 'validate_stage_results'
        assert report['collective_220']['status'] == 'passed', '220_collective_not_validated'
        assert smoke['status'] == 'passed', 'weekly93_smoke8_failed'
        report['status'] = 'passed'
    except Exception as exc:
        report.update(status='failed', failed_stage=stage, error_type=type(exc).__name__,
            reason=str(exc)[:140] if isinstance(exc, AssertionError) else 'read_debug_controller_log')
    receipt.write_text(json.dumps(report, indent=2))
    (folder / 'controller-result.json').write_text(json.dumps(report, indent=2))
    exported = {k:report[k] for k in ('status', 'phase', 'run_id', 'log_dir', 'cann_root', 'blue_hosts_used',
        'ep64_started', 'arcvexa_tests_restarted', 'failed_stage', 'reason', 'error_type') if k in report}
    exported['hosts'] = [dict(host=r['host'], status=r['status'], sdk_matches_180=r.get('sdk_matches_180'),
        safe_to_use=r.get('safe_to_use'), nonidle_devices=[d['id'] for d in r.get('devices', []) if d['state'] != 'idle'])
        for r in report.get('inventory', [])]
    exported['collective_220'] = {k:report.get('collective_220', {}).get(k) for k in ('status', 'reason', 'npu_tests_run')}
    smoke = report.get('smoke8', {})
    exported['smoke8'] = {k:smoke[k] for k in ('status', 'run_id', 'output', 'failed_stage', 'reason', 'rank_stages',
        'ranks_reported', 'ranks_passed', 'cleanup_completed', 'all_8_devices_idle_after', 'single_device_jit_compile_load_passed') if k in smoke}
    exported['smoke8']['errors'] = [line[:220] for line in smoke.get('error_excerpt', [])[:2]]
    exported['first_errors'] = [dict(rank=r['rank'], message=r['message'][:260]) for r in report.get('first_errors', [])[:3]]
    print(json.dumps(exported))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
