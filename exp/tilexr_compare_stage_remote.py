"""复用既有 CANN/后端，先验证单机、再双机；八机入口保留为显式后续阶段。"""
import concurrent.futures
import datetime
import hashlib
import json
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import sys
import tarfile
import time

ROOT = Path('/home/c00996840/ai/exp')
VALIDATION = ROOT / '.exp-validation'
HOSTS = ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168',
         '141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208']
HISTORY_RUN = 'dispatch-ab-ep64-weekly93-20261205_121513'
CONTEXT_KEYS = ('total_bs', 'ep', 'tokens_per_rank', 'hidden', 'experts', 'topk', 'dtype',
                'routing', 'expert_alignment', 'do_expand', 'do_cpu_sync', 'do_zero_padding',
                'cached_handle', 'ffn_executed', 'lead_us', 'warmup', 'iterations', 'profiler_enabled')
STAGES = {'single-host': (1, 1, 2), 'two-host': (2, 1, 2), 'eight-host': (8, 3, 20)}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compact_metrics(summary, historical=False):
    result = {}
    for mode, metrics in summary['metrics'].items():
        kernel = metrics['pair_kernel_sum_us']
        all_samples = kernel['all_samples']
        median = 'median' if historical else 'p50'
        result[mode] = dict(pair_kernel_us={key: all_samples[key] for key in
            ('min', 'max', 'range', median) + (() if historical else ('p95', 'p99'))},
            pair_rank_spread_p50_us=kernel['across_rank_range_per_iteration'][median],
            pair_complete_api_p50_us=metrics['pair_complete_api_sum_us']['all_samples'][median])
        if not historical:
            for operation in ('dispatch', 'combine'):
                for name in ('calibration_host_us', 'calibration_kernel_us', 'release_skew_cycles'):
                    key = operation + '_' + name
                    if key in metrics:
                        result[mode][key + '_p50'] = metrics[key]['all_samples']['p50']
    return result


def main(options):
    assert set(options) <= {'action', 'commit', 'reuse'} and {'action', 'commit'} <= set(options)
    stage_action = options['action'].removeprefix('status-')
    assert stage_action in STAGES
    readonly = options['action'].startswith('status-')
    nnodes, warmup, iterations = STAGES[stage_action]
    hosts, world = HOSTS[:nnodes], nnodes * 8
    commit, reuse = options['commit'], options.get('reuse', False)
    assert re.fullmatch(r'[0-9a-f]{40}', commit) and isinstance(reuse, bool)
    base = VALIDATION / ('tilexr-' + commit[:12])
    mode = 'reuse' if reuse else 'fresh'
    receipt = ROOT / 'run/scripts' / ('tilexr-' + stage_action + '-' + commit[:12] + '-' + mode + '-result.json')
    if receipt.exists():
        saved = json.loads(receipt.read_text())
        assert saved['commit'] == commit and saved['reuse_calibration'] == reuse
        if not readonly:
            return dict(saved, read_only=True, reused_saved_receipt=True,
                        reason=saved.get('reason', 'existing_stage_no_replay'))
        run_id = saved['run_id']
        folder = ROOT / 'run/scripts' / run_id
    else:
        assert not readonly, 'no_saved_stage_receipt'
        run_id = 'tilexr-ep' + str(world) + '-' + commit[:12] + '-' + mode + '-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        folder = ROOT / 'run/scripts' / run_id
        folder.mkdir(parents=True, exist_ok=False)
        saved = None
    report = dict(status='failed', phase='tilexr_' + stage_action.replace('-', '_') + '_compare', commit=commit,
        run_id=run_id, hosts=hosts, reuse_calibration=reuse, tests_started=False, npu_tests_run=False,
        blue_hosts_used=False,
        scope='same_weekly93_and_backend_business_smoke' if world < 64 else 'same_weekly93_and_backend_direct_ep64',
        smoke_only=world < 64, log_dir=str(folder))
    if saved is None:
        with receipt.open('x') as stream:
            json.dump(dict(report, status='running'), stream)

    def checkpoint():
        if not readonly:
            (folder / 'controller-result.json').write_text(json.dumps(report, indent=2))
            receipt.write_text(json.dumps(report, indent=2))

    counter = 0
    def execute(index, action, extra=None, timeout=100):
        nonlocal counter
        counter += 1
        payload = dict(action=action, commit=commit, run_id=run_id, node_rank=index, reuse=reuse,
                       nnodes=nnodes, warmup=warmup, iterations=iterations)
        payload.update(extra or {})
        source = ('PAYLOAD=' + repr(payload) + '\nSTATUS_SOURCE=' + repr(STATUS_SOURCE) +
                  '\nOCCUPANT_SOURCE=' + repr(OCCUPANT_SOURCE) + '\n' + NODE_SOURCE).encode()
        command = ['python3', '-B', '-']
        if index:
            command = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                '-o', 'StrictHostKeyChecking=accept-new', 'root@' + hosts[index], shlex.join(command)]
        path = folder / (str(counter) + '-' + action + '-' + str(index) + '.log')
        with path.open('xb') as log:
            try:
                process = subprocess.run(command, input=source, stdout=subprocess.PIPE, stderr=log, timeout=timeout)
                log.write(process.stdout)
                row = json.loads(process.stdout)
                row.update(host=hosts[index], exit_code=process.returncode)
                if process.returncode:
                    row['status'] = 'failed'
                return row
            except BaseException as exc:
                return dict(status='failed', host=hosts[index], error_type=type(exc).__name__, log=str(path))

    def parallel(action, extra=None, timeout=100):
        with concurrent.futures.ThreadPoolExecutor(max_workers=nnodes) as pool:
            return list(pool.map(lambda index: execute(index, action, extra, timeout), range(nnodes)))

    def require(rows, reason):
        failures = [row for row in rows if row.get('status') != 'passed']
        if failures:
            report['failed_nodes'] = [{key: row[key] for key in ('host', 'reason', 'error_type') if key in row} for row in failures]
        assert not failures, reason

    if readonly:
        rows = parallel('state', timeout=45)
        return dict(status='passed' if all(row['status'] == 'passed' for row in rows) else 'failed',
                    read_only=True, inspection_complete=True, commit=commit, run_id=run_id,
                    controller_status=saved['status'], nodes=rows, tests_restarted=False)

    started = False
    forced = False
    def interrupted(signum, frame):
        raise InterruptedError('controller_signal_' + str(signum))
    previous_handlers = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        if stage_action == 'two-host':
            report['stage'] = 'verify_single_host_prerequisite'
            prerequisite = ROOT / 'run/scripts' / ('tilexr-single-host-' + commit[:12] + '-' + mode + '-result.json')
            single = json.loads(prerequisite.read_text())
            assert single['status'] == 'passed' and single['commit'] == commit and single['reuse_calibration'] == reuse
            assert single['ranks_reported'] == single['ranks_passed'] == single['cleanup_completed'] == 8
            assert single['context']['ep'] == 8 and single['context']['warmup'] == 1 and single['context']['iterations'] == 2
            assert single['live_owned_pids'] == [], 'single_host_owned_processes_unconfirmed'
            report['single_host_prerequisite_run_id'] = single['run_id']
        report['stage'] = 'verify_prepared_candidate'
        checkpoint()
        prepared = json.loads((base / 'prepare-result.json').read_text())
        clock = json.loads((base / 'clock/manifest.json').read_text())
        assert prepared['status'] == clock['status'] == 'passed' and prepared['commit'] == clock['commit'] == commit
        native = list((base / 'clock/site/exp_clock_pr1').glob('_C.*.so'))
        assert len(native) == 1 and digest(native[0]) == prepared['clock_binary_sha256'] == clock['binary_sha256']
        source = base / 'source'
        assert subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], timeout=20).decode().strip() == commit
        assert not subprocess.check_output(['git', '-C', str(source), 'status', '--porcelain'], timeout=20).strip()
        for name, expected in clock['source_files_sha256'].items():
            assert digest(source / name) == expected, 'candidate_source_hash_mismatch'
        report['clock_binary_sha256'] = clock['binary_sha256']
        history = None
        if world == 64:
            history = json.loads((ROOT / 'run/scripts' / HISTORY_RUN / 'metrics.json').read_text())
            report['historical_run_id'] = HISTORY_RUN
            historical_controller = ROOT / 'run/scripts' / HISTORY_RUN / 'controller-result.json'
            report['historical_original_controller_status'] = (json.loads(historical_controller.read_text()).get('status')
                if historical_controller.is_file() else 'not_recorded_here')
            report['historical_metrics'] = compact_metrics(history, historical=True)
            report['historical_comparison_scope'] = 'same_business_kernel_configuration; host_instrumentation_differs'
        backend = VALIDATION / 'dispatch-backend-weekly93'
        backend_manifest = json.loads((backend / 'manifest.json').read_text())
        backend_files = {str(path.relative_to(backend / 'site')): digest(path)
                         for path in (backend / 'site/deep_ep').rglob('*.py') if path.is_file() and not path.is_symlink()}
        assert backend_files and backend_manifest['backend_revision'] == 'f5ea3045ba7f5c181b10f804f1eabd572db7b431'
        report['stage'] = 'verify_participating_host_environment'
        environments = parallel('environment', dict(backend_files=backend_files))
        require(environments, 'one_or_more_environment_mismatches')
        assert all(row['library_fingerprints'] == environments[0]['library_fingerprints'] for row in environments)
        report['environment'] = environments
        report['backend_binary_sha256'] = environments[0]['backend_binary_sha256']

        report['stage'] = 'publish_fixed_candidate'
        files = {}
        tracked = subprocess.check_output(['git', '-C', str(source), 'ls-files'], timeout=20).decode().splitlines()
        for name in tracked:
            path = source / name
            if path.is_file() and not path.is_symlink():
                files['source/' + name] = path
        for relative in ('third-party/deep-jit/include', 'third-party/magic_enum/include'):
            for path in (source / relative).rglob('*'):
                if path.is_file() and not path.is_symlink():
                    files['source/' + str(path.relative_to(source))] = path
        for path in (base / 'clock/site').rglob('*'):
            if path.is_file() and not path.is_symlink() and '__pycache__' not in path.parts:
                files[str(path.relative_to(base))] = path
        files['clock/manifest.json'] = base / 'clock/manifest.json'
        support = base / 'stage_support'
        support.mkdir(exist_ok=True)
        for name, content in [('tilexr_compare_stage_node.py', NODE_SOURCE), ('check_npu_status.py', STATUS_SOURCE),
                              ('inspect_occupants_node.py', OCCUPANT_SOURCE)]:
            path = support / name
            data = content.encode()
            if path.exists():
                assert path.read_bytes() == data, 'existing_support_source_differs'
            else:
                with path.open('xb') as stream:
                    stream.write(data)
            files['stage_support/' + name] = path
        digests = {name: digest(path) for name, path in files.items()}
        archive = VALIDATION / ('tilexr-transfer-' + run_id + '.tar')
        with tarfile.open(archive, 'x') as package:
            for name, path in files.items():
                info = tarfile.TarInfo(name)
                info.size = path.stat().st_size
                with path.open('rb') as stream:
                    package.addfile(info, stream)
        deployment = dict(digests=digests, archive=str(archive), archive_sha256=digest(archive),
                          clock_binary_sha256=clock['binary_sha256'])
        report.update(deployment_archive_sha256=deployment['archive_sha256'], deployment_files=len(files))
        states = parallel('archive-state', deployment)
        require(states, 'transfer_archive_collision')
        def upload(index):
            if index == 0 or states[index]['archive_exists']:
                return dict(status='passed', host=hosts[index])
            with (folder / ('scp-' + str(index) + '.log')).open('xb') as log:
                process = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                    '-o', 'StrictHostKeyChecking=accept-new', str(archive), 'root@' + hosts[index] + ':' + str(archive)],
                    stdout=log, stderr=log, timeout=180)
            return dict(status='passed' if process.returncode == 0 else 'failed', host=hosts[index])
        with concurrent.futures.ThreadPoolExecutor(max_workers=nnodes) as pool:
            require(list(pool.map(upload, range(nnodes))), 'candidate_transfer_failed')
        require(parallel('install', deployment, timeout=180), 'candidate_install_failed')
        report['stage'] = 'three_consecutive_idle_checks'
        deadline, consecutive = time.monotonic() + 180, 0
        while consecutive < 3:
            rows = parallel('occupancy', timeout=75)
            safe = all(row.get('safe_to_use') is True and row.get('status') == 'passed' for row in rows)
            consecutive = consecutive + 1 if safe else 0
            report.update(consecutive_idle_checks=consecutive, last_occupancy=rows)
            checkpoint()
            assert time.monotonic() < deadline, 'devices_busy_or_unknown_no_test_started'
            if consecutive < 3:
                time.sleep(5)
        with socket.socket() as listener:
            listener.bind(('', 0))
            port = listener.getsockname()[1]
        report.update(stage='start_owned_nodes', master_port=port)
        starts = parallel('start-owner', dict(port=port))
        started = True
        require(starts, 'one_or_more_owner_launches_failed')
        deadline = time.monotonic() + 160
        while True:
            rows = parallel('state', timeout=45)
            require(rows, 'node_readiness_query_failed')
            assert not any(row.get('done') for row in rows), 'node_failed_before_release'
            if all(row.get('owner', {}).get('status') == 'ready' for row in rows):
                break
            assert time.monotonic() < deadline, 'nodes_not_ready_before_timeout'
            time.sleep(1)
        report.update(stage='release_participating_nodes', tests_started=True, npu_tests_run=True)
        checkpoint()
        require(parallel('release'), 'one_or_more_release_failed')
        report['stage'] = 'wait_participating_nodes'
        deadline = time.monotonic() + 1100
        while True:
            rows = parallel('state', timeout=45)
            require(rows, 'node_completion_query_failed')
            assert not any(row.get('done', {}).get('status') == 'failed' for row in rows), 'one_or_more_nodes_failed'
            if all(row.get('done') and row.get('owner_process_state') != 'owned' for row in rows):
                break
            assert time.monotonic() < deadline, 'participating_host_execution_timeout'
            time.sleep(2)
        report['stage'] = 'collect_and_aggregate'
        collected = parallel('collect', timeout=160)
        require(collected, 'node_collection_failed')
        ranks = [rank for row in collected for rank in row['ranks']]
        (folder / 'rank-results.json').write_text(json.dumps(ranks))
        report.update(ranks_reported=len(ranks), ranks_passed=sum(rank['status'] == 'passed' for rank in ranks),
                      cleanup_completed=sum(rank.get('cleanup_completed') is True for rank in ranks))
        assert len(ranks) == report['ranks_passed'] == report['cleanup_completed'] == world
        assert all(row['done']['status'] == 'passed' and row['worker_node']['status'] == 'passed' for row in collected)
        assert all(not row['postflight']['live_owned_pids'] and not row['postflight']['process_identity_unknown']
                   and not row['postflight']['owned_occupant_pids'] and not row['postflight']['unknown_occupant_pids']
                   and row['postflight']['occupancy_inspection_complete'] for row in collected), 'postflight_ownership_unconfirmed'
        sys.path.insert(0, str(source / 'scripts/clock_ab'))
        from compare_summary import aggregate_compare
        metrics = aggregate_compare(ranks)
        matches = {key: metrics['context'][key] == history['context'][key] for key in CONTEXT_KEYS} if history else None
        assert matches is None or all(matches.values()), 'historical_business_context_mismatch'
        report.update(status='passed', stage='completed', context=metrics['context'],
                      historical_context_match=matches, metrics=compact_metrics(metrics),
                      performance_scope=metrics['performance_scope'], measured_pair_samples=metrics['measured_pair_samples'],
                      samples_per_mode=metrics['samples_per_mode'], metrics_file=str(folder / 'metrics.json'),
                      postflight=[dict(host=row['host'], **row['postflight']) for row in collected],
                      live_owned_pids=[])
        report['all_' + str(world) + '_devices_idle_after'] = all(row['postflight']['all_devices_idle'] for row in collected)
        (folder / 'metrics.json').write_text(json.dumps(metrics, indent=2))
    except BaseException as exc:
        report.update(status='failed', failed_stage=report.get('stage'), error_type=type(exc).__name__,
                      reason=str(exc)[:160] if isinstance(exc, AssertionError) else 'read_saved_stage_log')
        if started:
            parallel('abort', timeout=45)
            deadline = time.monotonic() + 100
            while time.monotonic() < deadline:
                states = parallel('state', timeout=45)
                if all(row.get('done') for row in states):
                    break
                time.sleep(2)
            else:
                parallel('terminate-owned', timeout=45)
                time.sleep(30)
                forced_rows = parallel('kill-owned', timeout=45)
                forced = any(row.get('forced_kill') is True for row in forced_rows)
            collected = parallel('collect', timeout=160)
            (folder / 'failed-node-evidence.json').write_text(json.dumps(collected))
            report.update(forced_kill=forced, cleanup_unconfirmed=forced,
                          postflight=[dict(host=row['host'], **row['postflight']) for row in collected if 'postflight' in row],
                          ranks_reported=sum(len(row.get('ranks', [])) for row in collected),
                          error_excerpt=[message for row in collected for message in row.get('error_excerpt', [])][:3])
    finally:
        for sig, previous in previous_handlers.items():
            signal.signal(sig, previous)
    checkpoint()
    return report


if __name__ == '__main__':
    result = main(OPTIONS)
    print(json.dumps(result))
    raise SystemExit(0 if result['status'] == 'passed' else 1)
