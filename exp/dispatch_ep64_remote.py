"""在绿区八机部署同一产物并执行正式 dispatch/combine 时钟 A/B。"""
import concurrent.futures
import datetime
import hashlib
import json
from pathlib import Path
import shlex
import socket
import subprocess
import tarfile
import time

ROOT = Path('/home/c00996840/ai/exp')
VALIDATION = ROOT / '.exp-validation'
WEEKLY93_MODE = globals().get('WEEKLY93_MODE', False)
COLLECTIVE_ONLY = globals().get('COLLECTIVE_ONLY', False)
assert not COLLECTIVE_ONLY or WEEKLY93_MODE
BACKEND_NAME = 'dispatch-backend-weekly93' if WEEKLY93_MODE else 'dispatch-backend'
CLOCK_NAME = 'clock-focused-weekly93-cxx17' if WEEKLY93_MODE else 'clock-focused-cxx17'
CANN = '/home/c00996840/pkg/cann-9.3.0' if WEEKLY93_MODE else '/home/Ascend/cann-9.2.0'
HOSTS = ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168',
         '141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208']
CONTROLLER_HOST = '141.61.54.180'
BUSINESS_TWO_HOSTS = globals().get('BUSINESS_TWO_HOSTS', False)
BUSINESS_FOUR_HOSTS = globals().get('BUSINESS_FOUR_HOSTS')
assert BUSINESS_FOUR_HOSTS is None or (BUSINESS_FOUR_HOSTS in ('1234', '5678') and WEEKLY93_MODE
    and not BUSINESS_TWO_HOSTS and not COLLECTIVE_ONLY)
BUSINESS_SMOKE = BUSINESS_TWO_HOSTS or BUSINESS_FOUR_HOSTS is not None
EIGHT_AFTER_FOUR = globals().get('EIGHT_AFTER_FOUR', False)
assert not EIGHT_AFTER_FOUR or (WEEKLY93_MODE and not BUSINESS_SMOKE and not COLLECTIVE_ONLY)
assert not BUSINESS_TWO_HOSTS or (WEEKLY93_MODE and not COLLECTIVE_ONLY)
BUSINESS_PAIR = globals().get('BUSINESS_PAIR')
RETRY_UNSTARTED_PAIRS = globals().get('RETRY_UNSTARTED_PAIRS', False)
RETRY_PAIR34 = globals().get('RETRY_PAIR34', False)
STABLE_PAIR34 = globals().get('STABLE_PAIR34', False)
CONTINUE_IDLE_PAIR34 = globals().get('CONTINUE_IDLE_PAIR34', False)
PORT_RANGE_PAIR34 = globals().get('PORT_RANGE_PAIR34', False)
BUSINESS_PAIR_HOSTS = {'12': HOSTS[0:2], '34': HOSTS[2:4], '56': HOSTS[4:6], '78': HOSTS[6:8]}
assert BUSINESS_PAIR is None or (BUSINESS_TWO_HOSTS and BUSINESS_PAIR in BUSINESS_PAIR_HOSTS)
assert not RETRY_PAIR34 or (BUSINESS_TWO_HOSTS and BUSINESS_PAIR == '34' and not RETRY_UNSTARTED_PAIRS)
assert not STABLE_PAIR34 or RETRY_PAIR34
assert not CONTINUE_IDLE_PAIR34 or STABLE_PAIR34
assert not PORT_RANGE_PAIR34 or (BUSINESS_TWO_HOSTS and BUSINESS_PAIR == '34' and not RETRY_PAIR34)
if globals().get('COLLECTIVE_TWO_HOSTS', False):
    assert COLLECTIVE_ONLY and WEEKLY93_MODE
    HOSTS = ['141.61.54.220', '141.61.54.216']
if BUSINESS_TWO_HOSTS:
    HOSTS = BUSINESS_PAIR_HOSTS[BUSINESS_PAIR] if BUSINESS_PAIR is not None else ['141.61.54.220', '141.61.54.216']
if BUSINESS_FOUR_HOSTS is not None:
    HOSTS = HOSTS[:4] if BUSINESS_FOUR_HOSTS == '1234' else HOSTS[4:]
WORLD = len(HOSTS) * 8
NPU_PORT_RANGE = '31000-31127' if PORT_RANGE_PAIR34 or BUSINESS_FOUR_HOSTS is not None or EIGHT_AFTER_FOUR else None


def wait_stable_idle(probe, record, timeout=600, required=3):
    deadline = time.monotonic() + timeout
    consecutive = 0
    while True:
        rows = probe()
        safe = bool(rows) and all(r.get('status') == 'passed' and r.get('safe_to_use') is True for r in rows)
        consecutive = consecutive + 1 if safe else 0
        record(rows, consecutive)
        assert time.monotonic() < deadline, 'devices_busy_or_unknown_no_test_started'
        if consecutive >= required:
            return rows
        time.sleep(5)


def validate_idle_wait_retry(previous, hosts):
    assert previous['status'] == 'failed' and previous['hosts'] == hosts
    assert previous['tests_started'] is False and previous['npu_tests_run'] is False, 'previous_tests_started'
    assert previous['failed_stage'] == 'preflight_occupancy', 'previous_not_idle_wait'
    assert previous['reason'] == 'devices_busy_or_unknown_no_test_started'
    assert not previous.get('nodes') and not previous.get('ranks_reported'), 'previous_worker_effects_unknown'


def validate_four_host_stage(root):
    batch = json.loads((root / 'run/scripts/weekly93-two-four-host-groups-result.json').read_text())
    assert batch['status'] == 'passed' and batch['all_two_four_host_groups_passed'] is True
    assert len(batch['groups']) == 2 and {g['group'] for g in batch['groups']} == {'1234', '5678'}
    receipts = []
    for group, hosts in [('1234', HOSTS[:4]), ('5678', HOSTS[4:])]:
        path = root / ('run/scripts/weekly93-ep32-business-group' + group + '-result.json')
        row = json.loads(path.read_text())
        saved = next(g for g in batch['groups'] if g['group'] == group)
        assert saved['status'] == row['status'] == 'passed' and saved['run_id'] == row['run_id']
        assert saved['hosts'] == row['hosts'] == hosts, 'four_host_prerequisite_identity_mismatch'
        assert row['ranks_reported'] == row['ranks_passed'] == row['cleanup_completed'] == 32
        assert row['all_32_devices_idle_after'] is True and row['rank_stages'] == ['completed']
        assert row['measured_pair_samples'] == 128 and row['context']['ep'] == 32
        assert row['context']['iterations'] == 2 and row['context']['profiler_enabled'] is True
        assert row['hccl_npu_socket_port_range'] == '31000-31127'
        assert row['cann_root'] == CANN
        assert row['backend_binary_sha256'] == '7d06b6240eca432f52ac3a4a6c345e7ab762d4d7de7a36b0710b70f53097d748'
        assert row['clock_binary_sha256'] == '3854f42483d1a05ba8f11af5378af52ed4863ca91a68593e13cc2a5197c17b25'
        receipts.append(dict(group=group, hosts=hosts, run_id=row['run_id'], receipt=str(path)))
    return receipts


def main():
    run_id = ('dispatch-ab-ep64-weekly93-' if WEEKLY93_MODE else 'dispatch-ab-ep64-') + datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    if COLLECTIVE_ONLY:
        run_id = 'dispatch-ab-ep64-weekly93-collective-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        if WORLD == 16:
            run_id = run_id.replace('collective-', 'collective16-')
    if BUSINESS_TWO_HOSTS:
        run_id = run_id.replace('weekly93-', 'weekly93-business16-')
        if BUSINESS_PAIR is not None:
            run_id = run_id.replace('business16-', 'business16-pair' + BUSINESS_PAIR + '-')
    if BUSINESS_FOUR_HOSTS is not None:
        run_id = run_id.replace('weekly93-', 'weekly93-business32-group' + BUSINESS_FOUR_HOSTS + '-')
    base = VALIDATION / run_id
    folder = ROOT / 'run/scripts' / run_id
    receipt = ROOT / ('run/scripts/dispatch-ab-ep64-weekly93-result.json' if WEEKLY93_MODE else 'run/scripts/dispatch-ab-ep64-result.json')
    if COLLECTIVE_ONLY:
        receipt = ROOT / ('run/scripts/weekly93-ep' + str(WORLD) + '-collective-result.json')
    if BUSINESS_TWO_HOSTS:
        receipt = ROOT / 'run/scripts/weekly93-ep16-business-result.json'
        if BUSINESS_PAIR is not None:
            receipt = ROOT / ('run/scripts/weekly93-ep16-business-pair' + BUSINESS_PAIR + '-result.json')
    previous_pair_receipt = receipt
    if RETRY_UNSTARTED_PAIRS:
        assert BUSINESS_TWO_HOSTS and BUSINESS_PAIR is not None
        receipt = receipt.with_name(receipt.stem + '-retry1.json')
    if RETRY_PAIR34:
        previous_pair_receipt = receipt.with_name(receipt.stem + ('-retry2.json' if STABLE_PAIR34 else '-retry1.json'))
        receipt = receipt.with_name(receipt.stem + ('-retry3.json' if STABLE_PAIR34 else '-retry2.json'))
    if CONTINUE_IDLE_PAIR34:
        previous_pair_receipt = receipt
        receipt = receipt.with_name(receipt.name.replace('-retry3.json', '-retry4.json'))
    if PORT_RANGE_PAIR34:
        previous_pair_receipt = receipt.with_name(receipt.stem + '-retry4.json')
        receipt = receipt.with_name(receipt.stem + '-port-range.json')
    if BUSINESS_FOUR_HOSTS is not None:
        receipt = ROOT / ('run/scripts/weekly93-ep32-business-group' + BUSINESS_FOUR_HOSTS + '-result.json')
    if EIGHT_AFTER_FOUR:
        receipt = ROOT / 'run/scripts/dispatch-ab-ep64-weekly93-port-range-result.json'
    folder.mkdir(exist_ok=False)
    report = dict(status='failed', phase='dispatch_combine_clock_ab_ep64', run_id=run_id,
                  tests_started=False, npu_tests_run=False, log_dir=str(folder), arcvexa_tests_restarted=False,
                  blue_hosts_used=False)
    report['hosts'] = HOSTS
    if BUSINESS_SMOKE:
        report.update(phase='dispatch_combine_clock_ab_ep' + str(WORLD) + '_smoke',
            context=dict(ep=WORLD, total_bs=WORLD*4, tokens_per_rank=4, hidden=5120, experts=WORLD*6, topk=6,
                         dtype='bfloat16', warmup=1, iterations=2, profiler_enabled=True, ffn_executed=False))
    if NPU_PORT_RANGE is not None:
        report['hccl_npu_socket_port_range'] = NPU_PORT_RANGE
    if EIGHT_AFTER_FOUR:
        report['context'] = dict(ep=64, total_bs=256, tokens_per_rank=4, hidden=5120, experts=384,
            topk=6, dtype='bfloat16', warmup=3, iterations=20, profiler_enabled=True, ffn_executed=False)
    if PORT_RANGE_PAIR34:
        report['hccl_npu_socket_port_range'] = '31000-31127'
        report['validation_scope'] = 'same_business_smoke_with_explicit_npu_socket_port_range'
    if COLLECTIVE_ONLY:
        report.update(phase='weekly93_base_collective_ep' + str(WORLD), business_worker_imported=False,
                      context=dict(ep=WORLD, dtype='uint8', input_bytes_per_rank=2304,
                                   operations=['default_all_gather', 'reference_all_gather', 'reference_all_gather_object']))
    stage = 'verify_smoke_and_builds'

    def checkpoint():
        report['stage'] = stage
        (folder / 'controller-result.json').write_text(json.dumps(report, indent=2))
        if report.get('receipt_owned'):
            receipt.write_text(json.dumps(report, indent=2))

    def execute(host, action, payload, timeout=120):
        source = ('PAYLOAD=' + repr(dict(payload, action=action, base=str(base))) + '\n' + NODE_OPS_SOURCE).encode()
        argv = ['python3', '-B', '-']
        if host != CONTROLLER_HOST:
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

    def parallel(action, factory, timeout=120):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(lambda pair: execute(pair[1], action, factory(*pair), timeout), enumerate(HOSTS)))

    def require(rows, reason):
        failed = [r for r in rows if r.get('status') != 'passed']
        if failed:
            report['failed_nodes'] = [{k: r[k] for k in ('host', 'reason', 'error_type') if k in r} for r in failed]
        assert not failed, reason

    try:
        if EIGHT_AFTER_FOUR:
            stage = 'verify_two_four_host_groups_passed'
            report['four_host_prerequisites'] = validate_four_host_stage(ROOT)
        if PORT_RANGE_PAIR34:
            previous = json.loads(previous_pair_receipt.read_text())
            checked = json.loads((ROOT / 'run/scripts/weekly93-pair34-port-inspection-result.json').read_text())
            assert previous['run_id'] == checked['run_id'] == 'dispatch-ab-ep64-weekly93-business16-pair34-20261205_114006'
            assert previous['status'] == 'failed' and previous['hosts'] == HOSTS and previous['ranks_reported'] == 16
            assert previous['rank_stages'] == ['init_communication_groups'] and checked['status'] == 'passed'
            assert len(checked['hosts']) == 2 and {r['host'] for r in checked['hosts']} == set(HOSTS)
            assert all(not r['live_owned_pids'] and not r['process_identity_unknown'] and r['forced_kill'] is False
                and any('listen the port 16666 failed' in err['message'] for err in r['first_hccl_errors'])
                and any('HCCL_NPU_SOCKET_PORT_RANGE is not set' in c['message'] for c in r['port_selection_context']) for r in checked['hosts'])
            stage = 'verify_previous_channel_failure_exit'
            report['previous_channel_exit_checks'] = parallel('verify_pair34_channel_exit', lambda i,h:{})
            require(report['previous_channel_exit_checks'], 'previous_channel_failure_processes_unconfirmed')
            report['previous_run_id'] = previous['run_id']
        if RETRY_PAIR34:
            previous = json.loads(previous_pair_receipt.read_text())
            assert previous['status'] == 'failed' and previous['hosts'] == HOSTS
            if CONTINUE_IDLE_PAIR34:
                validate_idle_wait_retry(previous, HOSTS)
                assert previous['run_id'] == 'dispatch-ab-ep64-weekly93-business16-pair34-20261205_112640'
            elif STABLE_PAIR34:
                assert previous['run_id'] == 'dispatch-ab-ep64-weekly93-business16-pair34-20261205_112300'
                assert previous['npu_tests_run'] is False and previous['failed_stage'] == 'wait_all_nodes_ready'
                assert len(previous['nodes']) == 2 and all(row['status'] == 'failed'
                    and 'torchrun_pid' not in row and row['forced_kill'] is False for row in previous['nodes'])
            else:
                checked = json.loads((ROOT / 'run/scripts/weekly93-pair34-failure-inspection-result.json').read_text())
                assert previous['run_id'] == checked['run_id'] == 'dispatch-ab-ep64-weekly93-business16-pair34-20261205_111303'
                assert previous['ranks_reported'] == 0 and previous['npu_tests_run'] is False
                assert checked['status'] == 'passed' and checked['inspection_complete']
                assert len(checked['hosts']) == 2 and {row['host'] for row in checked['hosts']} == set(HOSTS)
                assert all(row['completion_recorded'] and not row['live_owned_pids'] and not row['process_identity_unknown']
                    and row['ranks_reported'] == 0 and row['forced_kill'] is False for row in checked['hosts'])
            stage = 'verify_previous_pair34_exit'
            action = 'verify_pair34_never_launched' if CONTINUE_IDLE_PAIR34 else 'verify_pair34_preworker_exit'
            report['prior_pair_exit_checks'] = parallel(action, lambda i, h: dict(previous_run_id=previous['run_id']))
            require(report['prior_pair_exit_checks'], 'previous_pair34_effects_unconfirmed')
            report['previous_run_id'] = previous['run_id']
        if RETRY_UNSTARTED_PAIRS:
            previous = json.loads(previous_pair_receipt.read_text())
            assert previous['status'] == 'failed' and previous['hosts'] == HOSTS
            assert previous['npu_tests_run'] is False and previous['failed_stage'] == 'wait_all_nodes_ready'
            assert len(previous['nodes']) == 2
            assert all(row['status'] == 'failed' and 'torchrun_pid' not in row and not row['forced_kill'] for row in previous['nodes'])
            report['previous_run_id'] = previous['run_id']
        retry = globals().get('RETRY_WEEKLY93_EP64', False)
        if retry:
            previous = json.loads(receipt.read_text())
            assert WEEKLY93_MODE and previous['status'] == 'failed'
            assert previous['failed_stage'] == 'collect_and_aggregate' and previous['reason'] == 'one_or_more_nodes_failed'
            assert previous['ranks_reported'] == 0 and previous['npu_tests_run'] is False
            report['previous_run_id'] = previous['run_id']
            report['previous_exit_checks'] = parallel('verify_previous_exit', lambda i, h: dict(previous_run_id=previous['run_id']))
            require(report['previous_exit_checks'], 'previous_owned_processes_or_rank_effects_unconfirmed')
            (folder / 'previous-attempt.json').write_bytes(receipt.read_bytes())
        else:
            assert not receipt.exists(), 'prior_ep64_attempt_requires_inspection'
        report['receipt_owned'] = True
        checkpoint()
        smoke_name = 'dispatch-ab-smoke8-weekly93-result.json' if WEEKLY93_MODE else 'dispatch-ab-smoke8-result.json'
        smoke = json.loads((ROOT / 'run/scripts' / smoke_name).read_text())
        assert smoke['status'] == 'passed' and smoke['ranks_passed'] == smoke['cleanup_completed'] == 8
        assert smoke['all_8_devices_idle_after'] and smoke['profiled_pair_samples'] == 32
        backend = json.loads((VALIDATION / BACKEND_NAME / 'manifest.json').read_text())
        clock = json.loads((VALIDATION / CLOCK_NAME / 'manifest.json').read_text())
        assert backend['status'] == clock['status'] == 'passed'
        assert backend['device_sources_unchanged']
        if WEEKLY93_MODE:
            checked = json.loads((ROOT / 'run/scripts/weekly93-debug-result.json').read_text())
            assert checked['status'] == 'passed' and checked['collective_220']['status'] == 'passed'
            assert smoke['single_device_jit_compile_load_passed']
            assert clock['cann_root'] == backend['cann_root'] == smoke['runtime_cann_root'] == CANN
            assert backend['binary_sha256'] == smoke['backend_binary_sha256'] == '7d06b6240eca432f52ac3a4a6c345e7ab762d4d7de7a36b0710b70f53097d748'
            assert clock['binary_sha256'] == smoke['clock_binary_sha256'] == '3854f42483d1a05ba8f11af5378af52ed4863ca91a68593e13cc2a5197c17b25'
            assert backend['patch_sha256'] == '0f9bbd8ddad2d808f6bca3f2590dc1e8a45a0e3a62844132cc93e8b284d33bda'
        else:
            assert clock['single_device_jit_compile_load_passed']
            assert backend['binary_sha256'] == smoke['backend_binary_sha256'] == 'e2302ed9a65b53f2b8008b29a180d5da73f52d0c6b28c215b66cf0e51baa0a30'
            assert clock['binary_sha256'] == '1706e1fc7b68ec0ac33e969356145d89cf7dd67e163677ecd87d2609fed5719f'
        assert clock['commit'] == '1f4270483ebff5553207bbd819223aee625cec85'
        report.update(commit=clock['commit'], backend_binary_sha256=backend['binary_sha256'],
                      clock_binary_sha256=clock['binary_sha256'], backend_patch_sha256=backend['patch_sha256'],
                      backend_revision=backend['backend_revision'], cann_root=CANN,
                      full_package_built=False, host_compatibility_patch=True)
        if BUSINESS_SMOKE or EIGHT_AFTER_FOUR:
            if BUSINESS_TWO_HOSTS and BUSINESS_PAIR is None:
                recovered = json.loads((ROOT / 'run/scripts/dispatch-ab-ep64-weekly93-collective16-20261205_024735/recovered-collective-validation.json').read_text())
                assert recovered['recovered_collective_passed'] and recovered['ranks_passed'] == recovered['cleanup_completed'] == 16
                assert [r['host'] for r in recovered['hosts']] == HOSTS
            stage = 'verify_failed_ep64_owned_exit'
            report['previous_exit_checks'] = parallel('verify_failed_ep64_exit', lambda i, h: {})
            require(report['previous_exit_checks'], 'previous_owned_processes_unconfirmed')
        stage = 'deployment_precheck'
        require(parallel('prepare', lambda i, h: dict(controller=h == CONTROLLER_HOST, backend=backend, clock=clock, collective_only=COLLECTIVE_ONLY)), 'deployment_precheck_failed')
        base.mkdir()
        for name, source in [('dispatch_ab_bench.py', WORKER_SOURCE), ('dispatch_profile.py', PROFILE_SOURCE),
                             ('dispatch_node_runner.py', NODE_RUNNER_SOURCE), ('check_npu_status.py', STATUS_SOURCE)]:
            (base / name).write_text(source, encoding='utf-8')
        if COLLECTIVE_ONLY:
            (base / 'collective_worker.py').write_text(COLLECTIVE_WORKER_SOURCE, encoding='utf-8')
        files = [p for p in (VALIDATION / BACKEND_NAME / 'site').rglob('*')
                 if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc']
        files += [VALIDATION / BACKEND_NAME / 'manifest.json'] + list(base.iterdir())
        if WEEKLY93_MODE:
            files += [p for p in (VALIDATION / CLOCK_NAME / 'site').rglob('*')
                      if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc']
            files += [VALIDATION / CLOCK_NAME / 'manifest.json']
        assert all(not p.is_symlink() and p.is_relative_to(VALIDATION) for p in files)
        digests = {p.relative_to(VALIDATION).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
        archive = VALIDATION / ('dispatch-ab-ep64-transfer-' + run_id + '.tar')
        with tarfile.open(archive, 'x') as package:
            for path in files:
                package.add(path, arcname=path.relative_to(VALIDATION).as_posix(), recursive=False)
        archive_hash = hashlib.sha256(archive.read_bytes()).hexdigest()
        stage = 'copy_backend_and_runners'
        def copy(host):
            with (folder / ('copy-' + host + '.log')).open('wb') as log:
                p = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                    '-o', 'StrictHostKeyChecking=accept-new', str(archive), 'root@' + host + ':' + str(archive)],
                    stdout=log, stderr=log, timeout=120)
                return dict(host=host, status='passed' if p.returncode == 0 else 'failed')
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            require(list(pool.map(copy, [host for host in HOSTS if host != CONTROLLER_HOST])), 'artifact_copy_failed')
        stage = 'verify_deployment_imports'
        report['deployment'] = parallel('install', lambda i, h: dict(controller=h == CONTROLLER_HOST, backend=backend, clock=clock,
            archive=str(archive), archive_sha256=archive_hash, digests=digests, collective_only=COLLECTIVE_ONLY), timeout=150)
        checkpoint()
        require(report['deployment'], 'deployment_verification_failed')
        stage = 'preflight_occupancy'
        if STABLE_PAIR34 or PORT_RANGE_PAIR34 or BUSINESS_FOUR_HOSTS is not None or EIGHT_AFTER_FOUR:
            def record_idle(rows, consecutive):
                report.update(final_preflight=rows, consecutive_idle_checks=consecutive, required_idle_checks=3)
                checkpoint()
            wait_stable_idle(lambda:parallel('occupancy', lambda i,h:{}, timeout=70), record_idle,
                             timeout=1800 if CONTINUE_IDLE_PAIR34 else 600)
        else:
            deadline = time.monotonic() + (600 if RETRY_PAIR34 else 120)
            while True:
                preflight = parallel('occupancy', lambda i, h: {}, timeout=70)
                report['final_preflight'] = preflight
                checkpoint()
                if all(r.get('status') == 'passed' and r.get('safe_to_use') is True for r in preflight):
                    break
                assert time.monotonic() < deadline, 'devices_busy_or_unknown_no_test_started'
                time.sleep(5)
        port = 29798 if EIGHT_AFTER_FOUR else (29797 if BUSINESS_FOUR_HOSTS is not None else (29796 if BUSINESS_TWO_HOSTS else ((29795 if WORLD == 16 else 29794) if COLLECTIVE_ONLY else (29793 if WEEKLY93_MODE else 29782))))
        if HOSTS[0] == CONTROLLER_HOST:
            with socket.socket() as sock:
                sock.bind(('0.0.0.0', port))
        stage = 'run_dispatch_combine_ab'
        report.update(tests_started=True, npu_tests_run=None, master_port=port)
        checkpoint()
        def launch(pair):
            index, host = pair
            argv = ['python3', '-B', str(base / 'dispatch_node_runner.py'), '--node-rank', str(index),
                    '--master', HOSTS[0], '--port', str(port), '--run-id', run_id, '--base', str(base)]
            if WEEKLY93_MODE:
                argv += ['--coordinated-start', '--rendezvous-timeout', '60']
            if COLLECTIVE_ONLY:
                argv += ['--collective-only', '--execution-timeout', '240', '--nnodes', str(len(HOSTS))]
            if BUSINESS_TWO_HOSTS:
                argv += ['--business-ep16', '--execution-timeout', '420', '--nnodes', '2']
            if BUSINESS_FOUR_HOSTS is not None:
                argv += ['--business-ep32', '--execution-timeout', '600', '--nnodes', '4']
            if NPU_PORT_RANGE is not None:
                argv += ['--hccl-npu-socket-port-range', NPU_PORT_RANGE]
            if host != CONTROLLER_HOST:
                argv = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host, shlex.join(argv)]
            with (folder / ('launch-' + host + '.log')).open('wb') as log:
                try:
                    p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=log, timeout=1000)
                    log.write(p.stdout)
                    row = json.loads(p.stdout)
                    row.update(host=host, exit_code=p.returncode)
                    if p.returncode:
                        row['status'] = 'failed'
                    return row
                except Exception as exc:
                    return dict(host=host, status='failed', error_type=type(exc).__name__, cleanup_unconfirmed=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(launch, pair) for pair in enumerate(HOSTS)]
            report['nodes'] = []
            aborted = False
            try:
                if WEEKLY93_MODE:
                    stage = 'wait_all_nodes_ready'
                    ready_deadline = time.monotonic() + 120
                    while True:
                        states = parallel('launch_state', lambda i, h: {}, timeout=35)
                        report['launch_readiness'] = states
                        checkpoint()
                        require(states, 'node_readiness_query_failed')
                        assert not any(r.get('node_status') == 'failed' for r in states), 'node_refused_coordinated_launch'
                        assert not any(f.done() for f in futures), 'node_owner_exited_before_cluster_release'
                        if all(r.get('ready') for r in states):
                            break
                        assert time.monotonic() < ready_deadline, 'all_node_readiness_timeout'
                        time.sleep(1)
                    stage = 'final_cluster_launch_gate'
                    gates = parallel('occupancy', lambda i, h: {}, timeout=70)
                    report['launch_gate'] = gates
                    require(gates, 'final_cluster_occupancy_query_failed')
                    assert all(r.get('safe_to_use') is True for r in gates), 'devices_not_idle_at_cluster_release'
                    require(parallel('release_launch', lambda i, h: {}, timeout=35), 'cluster_release_failed')
                    stage = 'run_dispatch_combine_ab'
                    checkpoint()
                for future in concurrent.futures.as_completed(futures):
                    row = future.result()
                    report['nodes'].append(row)
                    checkpoint()
                    if WEEKLY93_MODE and row['status'] != 'passed' and not aborted:
                        aborted = True
                        report['launch_abort'] = parallel('abort_launch', lambda i, h: {}, timeout=35)
            except Exception:
                if WEEKLY93_MODE and not aborted:
                    report['launch_abort'] = parallel('abort_launch', lambda i, h: {}, timeout=35)
                report['nodes'] = [future.result() for future in futures]
                raise
        stage = 'collect_and_aggregate'
        collected = parallel('collect', lambda i, h: dict(run_id=run_id, node_rank=i), timeout=90)
        (folder / 'rank-metrics-collection.json').write_text(json.dumps(collected))
        ranks = [r for node in collected for r in node.get('ranks', [])]
        report.update(ranks_reported=len(ranks), ranks_passed=sum(r['status'] == 'passed' for r in ranks),
                      cleanup_completed=sum(r.get('cleanup_completed') is True for r in ranks),
                      npu_tests_run=any(r.get('collective_attempted', False) if COLLECTIVE_ONLY else r['samples'] for r in ranks),
                      rank_stages=sorted({r['stage'] for r in ranks}))
        errors = [r['error'][:300] for r in ranks if r.get('error')]
        errors += [line for node in collected for line in node.get('error_excerpt', [])]
        report['error_excerpt'] = list(dict.fromkeys(errors))[:3]
        checkpoint()
        require(report['nodes'], 'one_or_more_nodes_failed')
        require(collected, 'result_collection_failed')
        if COLLECTIVE_ONLY:
            assert len(ranks) == WORLD and {r['rank'] for r in ranks} == set(range(WORLD))
            assert all(r['world'] == WORLD and r['payload_bytes'] == 2304 and r['correctness_passed']
                       and r['default_all_gather_passed'] and r['reference_all_gather_passed']
                       and r['reference_all_gather_object_passed'] and r['cleanup_completed'] for r in ranks)
            report.update(status='passed', collective_passed=True, correctness_passed=WORLD)
            summary = None
        else:
            summary = aggregate_dispatch(ranks, world=WORLD, iterations=2 if BUSINESS_SMOKE else 20)
        metrics_path = folder / 'metrics.json'
        if summary is not None:
            metrics_path.write_text(json.dumps(summary, indent=2))
            report.update({k: v for k, v in summary.items() if k != 'per_iteration'})
            report.update(status='passed', metrics_file=str(metrics_path))
            report['performance_scope'] = dict(input_bytes_per_token=10240, input_bytes_per_rank=40960,
            ranks=WORLD, npu_ids_per_host=list(range(8)),
            actual_aiv_per_rank='未采集；num_ai_cores 为后端理论核数',
            ccu_payload_bytes='未采集', loop_ms_bank='未采集',
            actual_peers_card_pairs_directions='未采集', concurrent_direction_mode='未采集',
            per_peer_bandwidth='未采集；本轮只比较 kernel 和完整 API 耗时',
            pair_aggregation='先同 rank 同轮 dispatch+combine，再求统计量',
            api_timing_includes_alignment_lead=True)
    except Exception as exc:
        report.update(status='failed', failed_stage=stage, error_type=type(exc).__name__,
                      reason=str(exc)[:180] if isinstance(exc, AssertionError) else 'read_saved_ep64_controller_log')
        if report.get('nodes'):
            report['failed_nodes'] = [{k:r[k] for k in ('host', 'reason', 'error_type') if k in r}
                                      for r in report['nodes'] if r['status'] != 'passed']
            if not any('torchrun_pid' in r for r in report['nodes']):
                report['npu_tests_run'] = False
    finally:
        if report['tests_started']:
            try:
                report['postflight'] = parallel('occupancy', lambda i, h: {}, timeout=70)
                report['all_' + str(WORLD) + '_devices_idle_after'] = all(r.get('status') == 'passed' and r.get('safe_to_use') is True for r in report['postflight'])
                if not report['all_' + str(WORLD) + '_devices_idle_after']:
                    report.update(status='failed', postflight_note='occupancy_not_confirmed_idle')
            except Exception as exc:
                report.update(status='failed', postflight_error=type(exc).__name__)
        checkpoint()
    if report['status'] == 'passed':
        exported = {k: v for k, v in report.items() if k not in ('deployment', 'nodes', 'postflight', 'final_preflight', 'receipt_owned')}
    else:
        exported = {k: report[k] for k in ('status', 'phase', 'run_id', 'failed_stage', 'reason', 'error_type',
            'tests_started', 'npu_tests_run', 'ranks_reported', 'ranks_passed', 'cleanup_completed', 'rank_stages',
            'all_64_devices_idle_after', 'all_32_devices_idle_after', 'all_16_devices_idle_after', 'hccl_npu_socket_port_range', 'error_excerpt', 'failed_nodes', 'log_dir', 'hosts', 'context') if k in report}
        if stage == 'preflight_occupancy':
            exported['preflight'] = [dict(host=r['host'], safe_to_use=r.get('safe_to_use')) for r in report['final_preflight']]
    print(json.dumps(exported))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
