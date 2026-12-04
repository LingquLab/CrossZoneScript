"""全卡空闲时通过 ArcVexa 正式执行 BF16 EP64 identity，用后保留结果与占用证据。"""
import concurrent.futures
import datetime
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys

ROOT = Path('/home/c00996840/ai/ArcVexa')
PYTHON = '/home/anaconda3/envs/arc-vexa/bin/python'
CANN = '/home/Ascend/cann-9.2.0'
TOOL = str(ROOT / '.arcvexa/toolchains/gcc13')
RECEIPT = ROOT / 'run/scripts/ep64-identity-run-result.json'


def main():
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    if RECEIPT.exists():
        assert globals().get('RESUME_PREFLIGHT', False), 'prior_identity_run_requires_read_only_inspection'
        prior = json.loads(RECEIPT.read_text())
        assert prior['failed_stage'] == 'preflight' and prior['tests_started'] is False
        assert not prior.get('launch_attempted') and not prior.get('controller_pid')
        RECEIPT.rename(RECEIPT.with_name('ep64-identity-run-previous-' + stamp + '.json'))
    assert (ROOT / 'REVISION').read_text().strip() == '323e1f5942b7cfb3eb856fc8c3a21f3881f2c151'
    output = ROOT / 'run' / ('ep64-identity-' + stamp)
    log_path = ROOT / 'run/scripts' / ('ep64-identity_' + stamp + '.log')
    report = dict(status='failed', tests_started=False, npu_tests_run=False, output=str(output), log=str(log_path),
                  parameters=dict(num_tokens=256, tokens_per_rank=4, ep=64, hidden_size=5120,
                                  num_experts=384, topk=6, dtype='bfloat16', warmup=1, iterations=3,
                                  routing='balanced', distinct_ranks=True, use_huge1g_page=False))
    stage = 'preflight'
    def checkpoint():
        RECEIPT.write_text(json.dumps(report, indent=2))
    def inspect(host, prerequisites=True):
        wait = globals().get('WAIT_OCCUPANCY', 0) if prerequisites else 0
        code = ('STATUS_SOURCE=' + repr(STATUS_SOURCE) + '\nPREREQUISITES=' + repr(prerequisites)
                + '\nWAIT_OCCUPANCY=' + repr(wait) + '\n' + PROBE)
        argv = [PYTHON, '-B', '-c', code]
        if host != HOSTS[0]:
            import shlex
            argv = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', 'root@' + host, shlex.join(argv)]
        try:
            p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=wait + 75)
            if p.returncode == 0:
                return dict(host=host, **json.loads(p.stdout))
            return dict(host=host, inspection_complete=False, exit_code=p.returncode)
        except (subprocess.TimeoutExpired, ValueError, OSError) as error:
            return dict(host=host, inspection_complete=False, error_type=type(error).__name__)
    def inspect_all(prerequisites):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(lambda h: inspect(h, prerequisites), HOSTS))
    try:
        report['preflight'] = inspect_all(True)
        checkpoint()
        assert all(r.get('inspection_complete') and r.get('safe_to_use') and r.get('runtime_ready')
                   and r.get('jit_toolkit_ready') for r in report['preflight']), 'preflight_not_ready_no_test_started'
        if globals().get('WAIT_OCCUPANCY', 0):
            report['wait_preflight'] = report['preflight']
            globals()['WAIT_OCCUPANCY'] = 0
            # 各机等待可能先后结束；启动前统一重查，避免使用较早的空闲结果。
            report['preflight'] = inspect_all(True)
            checkpoint()
            assert all(r.get('inspection_complete') and r.get('safe_to_use') and r.get('runtime_ready')
                       and r.get('jit_toolkit_ready') for r in report['preflight']), 'final_occupancy_not_ready_no_test_started'
        port = 29641
        for candidate in range(port, port + 3):
            with socket.socket() as sock:
                sock.bind(('0.0.0.0', candidate))
        env = dict(ARCVEXA_CONDA_PREFIX='/home/anaconda3/envs/arc-vexa',
                   ARCVEXA_DEEPEP_ASCEND_CANN_HOME=CANN, ASCEND_HOME_PATH=CANN, ASCEND_TOOLKIT_HOME=CANN,
                   LD_LIBRARY_PATH=TOOL + '/lib:/home/anaconda3/envs/arc-vexa/lib:' + CANN + '/lib64:'
                   '/usr/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common',
                   CXX=str(ROOT / '.arcvexa/build/ep64/compiler-cxx-d138d56027bc.sh'),
                   CPLUS_INCLUDE_PATH=TOOL + '/include')
        case = dict(name='deepep-ascend-ep64-total256-h5120-e384-k6', workload='deepep-ascend',
                    operation='dispatch-combine', mode='api', timeout=1200,
                    hosts=[dict(ssh='local' if i == 0 else 'root@' + host, address=host,
                                root=str(ROOT), python=PYTHON, env=env) for i, host in enumerate(HOSTS)],
                    input=dict(source='synthetic', num_tokens=256, hidden_size=5120, num_experts=384,
                               topk=6, dtype='bfloat16', seed=20261204,
                               routing=dict(pattern='balanced', distinct_ranks=True)),
                    execution=dict(nproc_per_node=8, first_npu=0, master_port=port, warmup=1, iterations=3),
                    backend_options=dict(use_huge1g_page=False))
        config = ROOT / 'run/scripts' / ('ep64-identity-case_' + stamp + '.json')
        config.write_text(json.dumps(dict(cases=[case]), indent=2))
        # 先执行无设备操作的参数计划，再启动正式框架。
        with log_path.open('xb') as log:
            plan = subprocess.run([PYTHON, str(ROOT / 'arcvexa'), 'batch', str(config), '--plan'],
                                  stdout=log, stderr=log, timeout=30)
            assert plan.returncode == 0, 'case_plan_failed'
            stage = 'run_identity'
            report.update(launch_attempted=True, config=str(config))
            checkpoint()
            proc = subprocess.Popen([PYTHON, str(ROOT / 'arcvexa'), 'batch', str(config), '--output', str(output)],
                                    stdout=log, stderr=log, start_new_session=True)
            report.update(tests_started=True, npu_tests_run=None, controller_pid=proc.pid)
            checkpoint()
            try:
                report['controller_exit_code'] = proc.wait(timeout=1280)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=10)
                raise
        stage = 'collect_results'
        summaries = list(output.glob('*/summary.json'))
        assert len(summaries) == 1, 'missing_or_duplicate_summary'
        summary = summaries[0]
        records = json.loads(summary.read_text())
        assert len(records) == 1
        record = records[0]
        ranks = [r for n in record['nodes'] for r in n.get('operator_results', [])]
        report.update(summary=str(summary), case_status=record['status'], ranks_reported=len(ranks),
                      ranks_passed=sum(r.get('status') == 'passed' for r in ranks),
                      correctness_passed=sum(r.get('correctness', {}).get('passed') is True for r in ranks),
                      cleanup_completed=sum(r.get('cleanup') == 'completed' for r in ranks),
                      samples=sum(len(r.get('samples', [])) for r in ranks),
                      nodes=[dict(host=n['address'], returncode=n['returncode'], cleanup=n.get('operator_cleanup'),
                                  log=n['log']) for n in record['nodes']])
        if report['samples']:
            report['npu_tests_run'] = True
        errors = [str(r['error'])[:350] for r in ranks if r.get('error')]
        if record['status'] != 'passed':
            for node in record['nodes']:
                path = summary.parent / node['log']
                if path.is_file():
                    errors += [line[:300] for line in path.read_text(errors='replace').splitlines()
                               if re.search(r'Error|error:|failed|not found|undefined symbol', line)][-2:]
        report['error_excerpt'] = list(dict.fromkeys(line for line in errors if not re.search(
            r'password|secret|Authorization|PRIVATE KEY', line, re.I)))[:5]
        assert report['controller_exit_code'] == 0 and record['status'] == 'passed', 'identity_execution_failed'
        assert len(ranks) == 64 and {r['rank'] for r in ranks} == set(range(64)), 'incomplete_ranks'
        assert report['ranks_passed'] == report['correctness_passed'] == report['cleanup_completed'] == 64
        assert all(len(r.get('samples', [])) == 3 for r in ranks), 'incomplete_samples'
        report['status'] = 'passed'
        report['npu_tests_run'] = True
    except Exception as error:
        report.update(failed_stage=stage, error_type=type(error).__name__, reason=str(error)[:180])
    finally:
        if report['tests_started']:
            report['postflight'] = inspect_all(False)
            report['all_64_devices_idle_after'] = all(r.get('safe_to_use') for r in report['postflight'])
            if not report['all_64_devices_idle_after']:
                report['status'] = 'failed'
        checkpoint()
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


PROBE = r'''
import json,subprocess,sys
from pathlib import Path
root=Path('/home/c00996840/ai/ArcVexa')
inventory=dict(version=1,defaults=dict(devices=list(range(8)),probe_timeout_seconds=12),environments=[dict(name='ep64-local',ssh='local')])
p=subprocess.run([sys.executable,'-B','-c',STATUS_SOURCE,'-','--wait-timeout',str(WAIT_OCCUPANCY),'--interval','5'],input=json.dumps(inventory).encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=WAIT_OCCUPANCY+60)
occupancy=json.loads(p.stdout)
devices=[dict(id=d['id'],state=d['state']) for e in occupancy['environments'] for d in e['devices']]
row=dict(inspection_complete=True,devices=devices,safe_to_use=p.returncode==0 and occupancy.get('safe_to_use') is True and len(devices)==8)
if PREREQUISITES:
    receipt=json.loads((root/'run/scripts/ep64-runtime-prepare-result.json').read_text())
    row['runtime_ready']=receipt['status']=='passed' and receipt.get('import_passed') is True
    cann=Path('/home/Ascend/cann-9.2.0')
    row['jit_toolkit_ready']=all((cann/p).is_file() for p in ('bin/bisheng','bin/ld.lld')) and (cann/'aarch64-linux/asc/include/adv_api').is_dir()
print(json.dumps(row))
'''


if __name__ == '__main__':
    raise SystemExit(main())
