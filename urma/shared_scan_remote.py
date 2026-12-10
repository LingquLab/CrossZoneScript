"""只复用已验证的共核产物；全卡空闲后测量，并保存逐条件分核对照。"""
import concurrent.futures
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import sys
import time
import uuid

BASE = Path('/opt/tilexr-comm-nightly-86d5')
HOME = BASE / 'shared-core-scan'
CANARY = BASE / 'shared-core-canary'


def main():
    assert not (BASE / 'state/nightly-suite.active.json').exists(), 'BASE_CONTROLLER_ACTIVE'
    assert not (BASE / 'short-watch/active.lock').exists(), 'BASE_WATCHER_ACTIVE'
    for name in ('mem32-bulk', 'shared-core-canary'):
        assert not (BASE / name / 'watch.lock').exists(), 'OTHER_WATCHER_ACTIVE'
        assert not list((BASE / name / 'state').glob('dispatch-nightly-*/active.lock')), 'OTHER_CONTROLLER_ACTIVE'
    passed = json.loads((CANARY / 'canary-run.json').read_text())
    assert passed['status'] == 'PASS' and passed['cases_passed'] == 1 and passed['cleanup_confirmed'], 'SHARED_CANARY_NOT_VALIDATED'
    assert passed['deployment_id'] == '9b08a18f05f9d8f2ff7320c29eb2c799c53b26af1af55073f292c5ef819d8d85'
    if CONFIG.get('watch_only'):
        assert HOME.is_dir(), 'PREPARED_SCAN_MISSING'
    else:
        assert not HOME.exists(), 'READ_EXISTING_SHARED_SCAN_BEFORE_REPLAY'
        HOME.mkdir()
    lock = os.open(HOME / 'watch.lock', os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.write(lock, str(os.getpid()).encode())
    os.close(lock)
    try:
        return resume_waiting() if CONFIG.get('watch_only') else execute(passed)
    finally:
        (HOME / 'watch.lock').unlink(missing_ok=True)


def verify_artifacts(transport, prepared):
    root = CANARY / 'suites/589a3af5ca92'
    artifacts = prepared['artifacts']
    assert any(a['name'] == 'python3' for a in artifacts), 'VALIDATED_ALIAS_MISSING'

    def verify(node):
        body = '''import hashlib,json,pathlib
root=pathlib.Path(ROOT)
for a in ARTIFACTS:
 assert hashlib.sha256((root/'build/urma_sgl'/a['name']).read_bytes()).hexdigest()==a['sha256'],'VALIDATED_BINARY_CHANGED'
for name,expected in OVERLAY.items():
 assert hashlib.sha256((root/'source/tools/urma_coalesce_bench'/name).read_bytes()).hexdigest()==expected,'VALIDATED_SOURCE_CHANGED'
for a in SDK:
 assert hashlib.sha256((root/a['path']).read_bytes()).hexdigest()==a['sha256'],'SDK_CHANGED'
print(json.dumps(dict(node=NODE,status='PASS',npu_test_run=False)))
'''
        fields = dict(ROOT=str(root), NODE=node, ARTIFACTS=artifacts,
                      OVERLAY=prepared['overlay_files_sha256'], SDK=prepared['sdk_artifacts'])
        return transport.call(node, '\n'.join(k + '=' + repr(v) for k, v in fields.items()) + '\n' + body, 60, 'verify-shared-reuse')

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        nodes = list(pool.map(verify, range(8)))
    verified = all(r.get('status') == 'PASS' and r.get('transport_exit') == 0 for r in nodes)
    assert verified, 'ARTIFACT_VERIFICATION_FAILED'
    return nodes


def execute(passed):
    state = HOME / 'state'
    for name in ('controller', 'state', 'logs'):
        (HOME / name).mkdir()
    for name, text in FILES.items():
        assert Path(name).name == name
        (HOME / 'controller' / name).write_text(text)
    cfg = json.loads((CANARY / 'cluster.json').read_text())
    prepared = json.loads((CANARY / 'prepare.json').read_text())
    assert cfg['implementation'] == 'shared-urma-mem-ring8' and prepared['shared_workers'] == 31
    assert prepared['dedicated_mem_workers'] == 0
    baseline = BASE / 'mem32-bulk/state/dispatch-nightly-pod94-mem32-bulk-20261209T111649Z-d73f95/summary.json'
    baseline_data = json.loads(baseline.read_text())
    selected = CONFIG['selected_case_names']
    assert len(set(selected)) == 108
    assert baseline_data['status'] == 'PASS' and baseline_data['cases_passed'] == 312
    old_cases = {n: baseline_data['cases'][n] for n in selected}
    assert all(c['status'] == 'PASS' and c['phase'] == 'ratio' for c in old_cases.values())
    sys.path.insert(0, str(HOME / 'controller'))
    from pod_transport import PodTransport
    from pod_run_grouped_nightly import main as run_controller
    transport = PodTransport(cfg, HOME / 'transport')
    artifacts = prepared['artifacts']
    nodes = verify_artifacts(transport, prepared)
    (HOME / 'setup.json').write_text(json.dumps(dict(status='VERIFIED', nodes=nodes, npu_test_run=False), indent=2))
    identity = dict(canary_deployment_id=passed['deployment_id'], source_tree_sha256=prepared['source_tree_sha256'],
                    overlay_files_sha256=prepared['overlay_files_sha256'], artifacts=artifacts, sdk_artifacts=prepared['sdk_artifacts'],
                    controller_sha256={n: hashlib.sha256(t.encode()).hexdigest() for n, t in FILES.items()},
                    selected_case_names=selected, batch_window_seconds=570, cooldown_seconds=60, batch_size=108)
    deployment = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    cfg.update(CONFIG, deployment_id=deployment, batch_size=108, batch_window_seconds=570, cooldown_seconds=60, retry_failed=0)
    assert 'resume_run_id' not in cfg, 'FRESH_RUN_REQUIRED'
    (HOME / 'cluster.json').write_text(json.dumps(cfg, indent=2))
    (HOME / 'MANIFEST.json').write_text(json.dumps(dict(identity, deployment_id=deployment,
        split_summary_sha256=hashlib.sha256(baseline.read_bytes()).hexdigest()), indent=2))
    stage = state / ('basic-cluster-stage-' + cfg['revision'][:12])
    stage.mkdir()
    (stage / 'summary.json').write_text(json.dumps(dict(status='PASS', revision=cfg['revision'], runtime='host',
        nodes=[dict(node=n, artifacts=artifacts) for n in range(8)])))

    return watch_and_run(cfg, baseline_data, old_cases, run_controller, transport, FILES['remote_dispatch_control.py'])


def load_prepared_scan():
    manifest = json.loads((HOME / 'MANIFEST.json').read_text())
    cfg = json.loads((HOME / 'cluster.json').read_text())
    assert manifest['canary_deployment_id'] == '9b08a18f05f9d8f2ff7320c29eb2c799c53b26af1af55073f292c5ef819d8d85'
    assert manifest['deployment_id'] == cfg['deployment_id']
    identity = {k: v for k, v in manifest.items() if k not in ('deployment_id', 'split_summary_sha256')}
    assert hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest() == cfg['deployment_id'], 'MANIFEST_IDENTITY_CHANGED'
    assert cfg['implementation'] == 'shared-urma-mem-ring8'
    assert len(set(cfg['selected_case_names'])) == 108 and cfg['selected_case_names'] == manifest['selected_case_names']
    assert cfg['batch_window_seconds'] == 570 and cfg['cooldown_seconds'] == 60 and cfg['batch_size'] == 108
    assert cfg['root_prefix'] == str(CANARY / 'suites') + '/' and 'resume_run_id' not in cfg
    for name, expected in manifest['controller_sha256'].items():
        assert Path(name).name == name
        assert hashlib.sha256((HOME / 'controller' / name).read_bytes()).hexdigest() == expected, 'PREPARED_CONTROLLER_CHANGED'
    admission = json.loads((HOME / 'admission.json').read_text())
    assert admission['status'] == 'WAITING_STABLE_IDLE' and admission['required_idle_seconds'] in (60, 180, 300)
    return cfg, manifest


def load_waiting_scan():
    assert not (HOME / 'latest.json').exists(), 'SCAN_ALREADY_LAUNCHED_INSPECT_ONLY'
    assert not list((HOME / 'state').glob('dispatch-nightly-*')), 'EXECUTION_STATE_ALREADY_EXISTS'
    return load_prepared_scan()


def confirm_foreign_abort(data, inspected_init_disconnect=False):
    assert data.get('status') == 'BLOCKED' and data.get('reason') == 'COMMON_ENVIRONMENT_FAILURE'
    assert data.get('npu_may_be_active') is False, 'PREVIOUS_NPU_STATE_UNKNOWN'
    clean = data.get('cleanup', [])
    assert len(clean) == 8 and {r.get('node') for r in clean} == set(range(8))
    assert all(r.get('status') == 'PASS' and r.get('owned_remaining') == 0 for r in clean), 'PREVIOUS_CLEANUP_UNCONFIRMED'
    batch = data['attempts'][-1]
    nodes = batch.get('nodes', [])
    assert len(nodes) == 8 and {r.get('node') for r in nodes} == set(range(8))
    bad = [r for r in nodes if r.get('status') != 'PASS']
    assert bad, 'NO_FOREIGN_INTERRUPTION_EVIDENCE'
    for row in bad:
        assert row.get('status') == 'FAIL' and row.get('reason') == 'FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY'
        devices = (row.get('occupancy_at_stop') or {}).get('devices', [])
        assert len(devices) == 8 and all(d.get('state') in ('idle', 'busy') for d in devices)
        assert any(d.get('foreign', 0) > 0 and any(p.get('exists') is True and p.get('program') and
                   p.get('task_tag') is False and p.get('test_path') is False for p in d.get('processes', []))
                   for d in devices), 'FOREIGN_PROCESS_NOT_IDENTIFIED'
    parsed = batch.get('harvest', [])
    assert len(parsed) == 8 and {r.get('node') for r in parsed} == set(range(8))
    for row in parsed:
        assert row.get('status') == 'PASS' and not row.get('failed_cases'), 'INTERRUPTION_HAS_ADDITIONAL_ERRORS'
        errors = row.get('errors', [])
        if errors or row.get('common_environment_error'):
            assert inspected_init_disconnect and errors and not row.get('passed_cases'), 'INTERRUPTION_HAS_ADDITIONAL_ERRORS'
            assert all(re.fullmatch(r'FAIL 创建 communicator code=-4', e.get('message', '')) for e in errors), 'UNINSPECTED_INIT_ERROR'
    if inspected_init_disconnect:
        assert data['run_id'] == 'pod94-shared-scan-20261210T021129Z-42c110'
        assert data['cases_passed'] == 0 and data['cases_failed'] == 0, 'INITIALIZATION_ONLY_RETRY_REQUIRED'


def load_foreign_resume(previous):
    cfg, manifest = load_prepared_scan()
    latest = json.loads((HOME / 'latest.json').read_text())
    assert latest.get('run_id') == previous and latest.get('cleanup_confirmed') is True, 'PREVIOUS_RUN_CHANGED'
    work = HOME / 'state' / ('dispatch-nightly-' + previous)
    assert not (work / 'active.lock').exists(), 'PREVIOUS_CONTROLLER_ACTIVE'
    data = json.loads((work / 'summary.json').read_text())
    assert data['run_id'] == previous and data['deployment_id'] == cfg['deployment_id']
    assert set(data['cases']) == set(cfg['selected_case_names']) and data['expected_cases'] == 108
    inspected = CONFIG.get('inspected_init_abort_run') == previous
    if inspected:
        assert previous == 'pod94-shared-scan-20261210T021129Z-42c110'
    confirm_foreign_abort(data, inspected)
    audit = dict(previous_run=previous, reason='CONFIRMED_FOREIGN_OCCUPANCY', cleanup_confirmed=True,
                 previous_summary_sha256=hashlib.sha256((work / 'summary.json').read_bytes()).hexdigest(),
                 requires_new_stable_idle_seconds=CONFIG.get('stable_idle_seconds', 60), sources_and_artifacts_unchanged=True,
                 inspected_init_disconnect=inspected, init_error_cause_proven=False)
    (HOME / ('foreign-resume-audit-' + previous + '.json')).write_text(json.dumps(audit, indent=2))
    return dict(cfg, resume_run_id=previous), manifest


def resume_waiting():
    previous = CONFIG.get('resume_after_foreign_run')
    cfg, manifest = load_foreign_resume(previous) if previous else load_waiting_scan()
    baseline = BASE / 'mem32-bulk/state/dispatch-nightly-pod94-mem32-bulk-20261209T111649Z-d73f95/summary.json'
    assert hashlib.sha256(baseline.read_bytes()).hexdigest() == manifest['split_summary_sha256'], 'SPLIT_COMPARISON_CHANGED'
    baseline_data = json.loads(baseline.read_text())
    old_cases = {n: baseline_data['cases'][n] for n in cfg['selected_case_names']}
    sys.path.insert(0, str(HOME / 'controller'))
    from pod_transport import PodTransport
    from pod_run_grouped_nightly import main as run_controller
    transport = PodTransport(cfg, HOME / 'transport')
    verify_artifacts(transport, manifest)
    body = (HOME / 'controller/remote_dispatch_control.py').read_text()
    return watch_and_run(cfg, baseline_data, old_cases, run_controller, transport, body)


def watch_and_run(cfg, baseline_data, old_cases, run_controller, transport, body):
    state = HOME / 'state'
    deployment = cfg['deployment_id']
    required_idle = CONFIG.get('stable_idle_seconds', 60)
    assert required_idle in (60, 180, 300)
    end = time.monotonic() + 900
    idle_since = None
    probe = 'shared-scan-idle-' + uuid.uuid4().hex[:12]
    while time.monotonic() < end:
        if (HOME / 'stop.requested').exists():
            print(json.dumps(dict(status='STOP_REQUESTED', npu_test_run=False)))
            return 0

        def gate(node):
            fields = dict(cfg, node=node, suite='dispatch', revision=cfg['revision'], run_id=probe, action='gate', seed=cfg['host'])
            return transport.call(node, 'CONFIG=' + repr(fields) + '\n' + body, 30, 'shared-scan-idle')

        tick = time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(gate, range(8)))
        assert all(r.get('status') == 'OBSERVED' and r.get('run_id') == probe and r.get('revision') == cfg['revision'] and
                   r.get('transport_exit') == 0 and len(r.get('devices', [])) == 8 and
                   all(d.get('state') in ('idle', 'busy') for d in r['devices']) for r in rows), 'OCCUPANCY_UNKNOWN'
        now = time.monotonic()
        all_idle = all(d['state'] == 'idle' for r in rows for d in r['devices'])
        idle_since = (idle_since if idle_since is not None else now) if all_idle else None
        (HOME / 'admission.json').write_text(json.dumps(dict(status='WAITING_STABLE_IDLE', required_idle_seconds=required_idle,
            idle_seconds=0 if idle_since is None else now-idle_since,
            nodes=[dict(node=r['node'], states=[d['state'] for d in r['devices']]) for r in rows]), indent=2))
        if idle_since is not None and now-idle_since >= required_idle:
            break
        time.sleep(max(0, 5-(time.monotonic()-tick)))
    else:
        print(json.dumps(dict(status='WAITING_IDLE_WINDOW_ENDED', npu_test_run=False, expected_cases=108, monitor_seconds=900,
                              required_idle_seconds=required_idle)))
        return 0

    run = 'pod94-shared-scan-' + time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()) + '-' + uuid.uuid4().hex[:6]
    settings = dict(cfg, run_id=run, suite='dispatch', start=True, max_wall_seconds=960, case_timeout_seconds=120)
    (HOME / 'latest.json').write_text(json.dumps(dict(status='LAUNCHING', run_id=run, deployment_id=deployment)))
    previous = Path.cwd()
    os.chdir(state)
    try:
        with (HOME / 'logs/scan.log').open('w') as log, contextlib.redirect_stdout(log):
            code = run_controller(settings)
    finally:
        os.chdir(previous)
    data = json.loads((state / ('dispatch-nightly-' + run) / 'summary.json').read_text())
    clean = data.get('cleanup', [])
    result = {k: data.get(k) for k in ('status', 'reason', 'run_id', 'cases_passed', 'cases_failed', 'cases_pending', 'npu_test_run')}
    result.update(expected_cases=108, implementation='shared-urma-mem-ring8', shared_workers=31, dedicated_mem_workers=0,
                  executable_name='python3', deployment_id=deployment, fresh_measurements=True, old_results_carried=0,
                  batch_window_seconds=570, cooldown_seconds=60, results_directory=str(state / ('dispatch-nightly-' + run)),
                  cleanup_confirmed=len(clean) == 8 and all(r.get('status') == 'PASS' and r.get('owned_remaining') == 0 for r in clean))
    pairs = []
    for name, current in data['cases'].items():
        if current['status'] != 'PASS':
            continue
        old = old_cases[name]
        assert current['config'] == old['config'] and current['metrics']['payload_bytes'] == old['metrics']['payload_bytes'], 'COMPARISON_CASE_OR_PAYLOAD_CHANGED'
        a = old['metrics']['bandwidth_gb_s_per_rank']['total']['p50']
        b = current['metrics']['bandwidth_gb_s_per_rank']['total']['p50']
        pairs.append(dict(name=name, config=current['config'], split_gb_s_per_rank=a, shared_gb_s_per_rank=b, shared_over_split=b/a))
    (HOME / 'comparison.json').write_text(json.dumps(dict(split_run_id=baseline_data['run_id'], shared_run_id=run, pairs=pairs), indent=2))
    result['comparison'] = dict(pairs=len(pairs), shared_faster=sum(p['shared_over_split'] > 1 for p in pairs),
        shared_over_split_median=statistics.median(p['shared_over_split'] for p in pairs) if pairs else None)
    result['batches'] = [{k: b.get(k) for k in ('execution', 'complete_cases', 'npu_window_seconds', 'collection_seconds')} for b in data.get('attempts', [])]
    (HOME / 'latest.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    return 0 if code == 0 and result['cleanup_confirmed'] and result['cases_passed'] == 108 else 2


if __name__ == '__main__':
    raise SystemExit(main())
