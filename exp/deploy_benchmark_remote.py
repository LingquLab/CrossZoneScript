"""180 协调隔离产物部署与 EP64 时钟微基准，详细结果保留绿区。"""
import concurrent.futures
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import tarfile
import time

ROOT = Path('/home/c00996840/ai/exp')
CXX17_BENCH = globals().get('CXX17_BENCH', False)
RESUME_PREFLIGHT = globals().get('RESUME_PREFLIGHT', False)
STANDARD = 'c++17' if CXX17_BENCH else 'c++20'
BASE = ROOT / ('.exp-validation/clock-focused-cxx17' if CXX17_BENCH else '.exp-validation/clock-focused')
HOSTS = ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168',
         '141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208']


def main():
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    run_id = ('clock-pr1-ep64-cxx17-' if CXX17_BENCH else 'clock-pr1-ep64-') + stamp
    folder = ROOT / 'run/scripts' / run_id
    folder.mkdir(exist_ok=False)
    receipt = ROOT / ('run/scripts/clock-ep64-cxx17-run-result.json' if CXX17_BENCH else 'run/scripts/clock-ep64-run-result.json')
    report = dict(status='failed', phase='exp_pr1_clock_ep64', tests_started=False, npu_tests_run=False,
                  run_id=run_id, log_dir=str(folder), arcvexa_tests_restarted=False,
                  context=dict(total_bs=256, tokens_per_rank=4, ep=64, hidden=5120, experts=384,
                               topk=6, dtype='bfloat16', warmup=3, iterations=20, lead_us=200000,
                               moe_executed=False, full_package_built=False, cann_root='/home/Ascend/cann-9.2.0',
                               device_cxx_standard=STANDARD, host_cxx_standard='c++20'))
    stage = 'verify_focused_build'
    def checkpoint():
        (folder / 'controller-result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        if not receipt.exists() or report.get('receipt_owned'):
            report['receipt_owned'] = True
            receipt.write_text(json.dumps(report, indent=2), encoding='utf-8')

    def execute(host, action, payload, timeout=120):
        source = ('PAYLOAD=' + repr(dict(payload, action=action, device_cxx_standard=STANDARD)) + '\n' + NODE_OPS_SOURCE).encode()
        argv = ['python3', '-B', '-']
        if host != HOSTS[0]:
            argv = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                    '-o', 'StrictHostKeyChecking=accept-new', 'root@' + host, shlex.join(argv)]
        path = folder / (action + '-' + host + '.log')
        with path.open('wb') as log:
            try:
                p = subprocess.run(argv, input=source, stdout=subprocess.PIPE, stderr=log, timeout=timeout)
                log.write(p.stdout)
                row = json.loads(p.stdout)
                row.update(host=host, exit_code=p.returncode)
                if p.returncode:
                    row['status'] = 'failed'
                return row
            except Exception as exc:
                return dict(host=host, status='failed', error_type=type(exc).__name__, log=str(path))

    def parallel(action, payload_factory, timeout=120):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(lambda item: execute(item[1], action, payload_factory(*item), timeout), enumerate(HOSTS)))

    def require(rows, reason):
        failed = [row for row in rows if row.get('status') != 'passed']
        if failed:
            report['failed_nodes'] = [{k: row[k] for k in ('host', 'reason', 'error_type') if k in row} for row in failed]
        assert not failed, reason

    try:
        if receipt.exists():
            assert RESUME_PREFLIGHT and CXX17_BENCH, 'prior_ep64_attempt_requires_read_only_inspection'
            previous_attempt = json.loads(receipt.read_text())
            assert previous_attempt['status'] == 'failed' and previous_attempt['failed_stage'] == 'preflight_occupancy'
            assert previous_attempt['tests_started'] is False and previous_attempt['npu_tests_run'] is False
            assert 'nodes' not in previous_attempt and 'master_port' not in previous_attempt
            assert previous_attempt['context'] == report['context'], 'resume_parameters_changed'
            assert len(previous_attempt['deployment']) == 8 and all(r['status'] == 'passed' for r in previous_attempt['deployment'])
            (folder / 'previous-attempt.json').write_bytes(receipt.read_bytes())
            report['resumed_from'] = dict(run_id=previous_attempt['run_id'],
                final_preflight=previous_attempt.get('final_preflight', previous_attempt.get('preflight')))
            report['receipt_owned'] = True
        else:
            assert not RESUME_PREFLIGHT, 'expected_prior_preflight_missing'
        manifest = json.loads((BASE / 'manifest.json').read_text())
        assert manifest['status'] == 'passed' and manifest['focused_build_passed'] and manifest['focused_import_passed']
        assert manifest['commit'] == '1f4270483ebff5553207bbd819223aee625cec85'
        if CXX17_BENCH:
            assert manifest['device_cxx_standard'] == 'c++17' and manifest['single_device_jit_compile_load_passed']
            prior = json.loads((ROOT / 'run/scripts/clock-ep64-run-result.json').read_text())
            assert prior['status'] == 'failed' and prior['cleanup_completed'] == 64
            assert prior['all_64_devices_idle_after'] is True
        assert hashlib.sha256(Path(manifest['binary']).read_bytes()).hexdigest() == manifest['binary_sha256']
        report.update(commit=manifest['commit'], binary_sha256=manifest['binary_sha256'])
        checkpoint()
        sources = [('clock_bench.py', BENCH_SOURCE), ('node_runner.py', NODE_RUNNER_SOURCE),
                   ('check_npu_status.py', STATUS_SOURCE)]
        if RESUME_PREFLIGHT:
            stage = 'verify_existing_deployment'
            for name, source in sources:
                assert (BASE / name).read_text(encoding='utf-8') == source, 'deployed_runner_changed'
            files = [p for p in (BASE / 'site').rglob('*') if p.is_file() and p.suffix in ('.py', '.so')]
            files += [BASE / name for name in ('manifest.json', 'clock_bench.py', 'node_runner.py', 'check_npu_status.py')]
            digests = {p.relative_to(BASE).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
            deployed = parallel('verify-existing', lambda i, h: dict(manifest=manifest, bundle_files_sha256=digests), timeout=150)
        else:
            stage = 'deployment_precheck'
            rows = parallel('prepare', lambda i, h: dict(manifest=manifest, controller=i == 0))
            require(rows, 'deployment_precheck_failed')
            stage = 'publish_scoped_bundle'
            for name, source in sources:
                path = BASE / name
                assert not path.exists(), 'existing_runner_inspect_first'
                path.write_text(source, encoding='utf-8')
            files = [p for p in (BASE / 'site').rglob('*') if p.is_file() and p.suffix in ('.py', '.so')]
            files += [BASE / name for name in ('manifest.json', 'clock_bench.py', 'node_runner.py', 'check_npu_status.py')]
            assert all(not p.is_symlink() and p.is_relative_to(BASE) for p in files)
            digests = {p.relative_to(BASE).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
            archive = ROOT / '.exp-validation' / ('clock-focused-transfer-' + run_id + '.tar')
            with tarfile.open(archive, 'x') as package:
                for path in files:
                    package.add(path, arcname=path.relative_to(BASE).as_posix(), recursive=False)
            archive_hash = hashlib.sha256(archive.read_bytes()).hexdigest()
            def copy(host):
                with (folder / ('copy-' + host + '.log')).open('wb') as log:
                    p = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                                        '-o', 'StrictHostKeyChecking=accept-new', str(archive),
                                        'root@' + host + ':' + str(archive)], stdout=log, stderr=log, timeout=120)
                    return dict(host=host, status='passed' if p.returncode == 0 else 'failed')
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                copied = list(pool.map(copy, HOSTS[1:]))
            require(copied, 'bundle_copy_failed')
            stage = 'verify_deployed_imports'
            deployed = parallel('install', lambda i, h: dict(manifest=manifest, controller=i == 0,
                archive=str(archive), archive_sha256=archive_hash, bundle_files_sha256=digests), timeout=150)
        report['deployment'] = deployed
        checkpoint()
        require(deployed, 'deployment_import_failed')
        stage = 'preflight_occupancy'
        deadline = time.monotonic() + 120
        report['occupancy_rounds'] = []
        while True:
            # 每轮八机同时检查，不复用早先结束等待的主机状态。
            preflight = parallel('occupancy', lambda i, h: dict(wait=0), timeout=70)
            report['final_preflight'] = preflight
            report['occupancy_rounds'].append(preflight)
            checkpoint()
            if all(row.get('status') == 'passed' and row.get('safe_to_use') is True for row in preflight):
                break
            assert time.monotonic() < deadline, 'devices_busy_or_unknown_no_test_started'
            time.sleep(5)
        port = 29772 if CXX17_BENCH else 29771
        with socket.socket() as sock:
            sock.bind(('0.0.0.0', port))
        stage = 'run_smoke_then_measurements'
        report.update(tests_started=True, npu_tests_run=None, master_port=port)
        checkpoint()
        def launch(item):
            index, host = item
            argv = ['python3', '-B', str(BASE / 'node_runner.py'), '--node-rank', str(index),
                    '--master', HOSTS[0], '--port', str(port), '--run-id', run_id,
                    '--device-cxx-standard', STANDARD]
            if index:
                argv = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host, shlex.join(argv)]
            with (folder / ('launch-' + host + '.log')).open('wb') as log:
                try:
                    p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=log, timeout=820)
                    log.write(p.stdout)
                    row = json.loads(p.stdout)
                    row.update(host=host, exit_code=p.returncode)
                    return row
                except Exception as exc:
                    return dict(host=host, status='failed', error_type=type(exc).__name__, cleanup_unconfirmed=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            launched = list(pool.map(launch, enumerate(HOSTS)))
        report['nodes'] = launched
        stage = 'collect_results'
        collected = parallel('collect', lambda i, h: dict(run_id=run_id, node_rank=i), timeout=60)
        (folder / 'rank-metrics-collection.json').write_text(json.dumps(collected, indent=2), encoding='utf-8')
        report.update(ranks_reported=sum(len(row.get('ranks', [])) for row in collected),
                      ranks_passed=sum(r['status'] == 'passed' for row in collected for r in row.get('ranks', [])),
                      cleanup_completed=sum(r.get('cleanup_completed') is True for row in collected for r in row.get('ranks', [])),
                      npu_tests_run=any(r.get('samples') for row in collected for r in row.get('ranks', [])))
        errors = [r.get('error', '')[:240] for row in collected for r in row.get('ranks', []) if r.get('error')]
        errors += [line for row in collected for line in row.get('error_excerpt', [])]
        report['error_excerpt'] = list(dict.fromkeys(errors))[:3]
        checkpoint()
        require(launched, 'one_or_more_nodes_failed')
        require(collected, 'result_collection_failed')
        summary = aggregate(collected)
        (folder / 'metrics.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
        report.update({k: v for k, v in summary.items() if k not in ('per_iteration_max_us', 'release_skew_us')})
        report['metrics_file'] = str(folder / 'metrics.json')
        report['status'] = 'passed'
    except Exception as exc:
        report.update(status='failed', failed_stage=stage, error_type=type(exc).__name__,
                      reason=str(exc)[:180] if isinstance(exc, AssertionError) else 'read_saved_controller_log')
    finally:
        if report['tests_started']:
            try:
                postflight = parallel('occupancy', lambda i, h: dict(wait=0), timeout=70)
                report['postflight'] = postflight
                report['all_64_devices_idle_after'] = all(row.get('status') == 'passed' and row.get('safe_to_use') is True for row in postflight)
                if not report['all_64_devices_idle_after']:
                    report.update(status='failed', postflight_note='occupancy_not_confirmed_idle')
            except Exception as exc:
                report.update(status='failed', postflight_error=type(exc).__name__)
        checkpoint()
    if report['status'] == 'passed':
        exported = {k: report[k] for k in ('status', 'phase', 'run_id', 'commit', 'binary_sha256', 'context',
            'tests_started', 'npu_tests_run', 'ranks_passed', 'cleanup_completed', 'measured_samples',
            'aggregation', 'metrics', 'cold_setup_max_host_us', 'metrics_file', 'all_64_devices_idle_after')}
    else:
        exported = {k: report[k] for k in ('status', 'phase', 'run_id', 'failed_stage', 'reason', 'error_type',
            'tests_started', 'ranks_reported', 'ranks_passed', 'cleanup_completed', 'all_64_devices_idle_after',
            'npu_tests_run', 'error_excerpt', 'failed_nodes', 'log_dir', 'postflight_note') if k in report}
        if not report['tests_started'] and stage in ('preflight_occupancy',):
            exported['preflight'] = [dict(host=r['host'], safe_to_use=r.get('safe_to_use'),
                nonidle_devices=[d for d in r.get('devices', []) if d['state'] != 'idle'])
                for r in report.get('final_preflight', report.get('preflight', []))]
    print(json.dumps(exported))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
