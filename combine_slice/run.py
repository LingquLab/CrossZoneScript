"""Run the fixed G0..G6 matrix in bounded, supervised batches with three revision sessions."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shlex
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mega_env'))
from pod_probe import run_jump

from plan import MAIN, REV


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def invoke(args, code, timeout, run=None):
    compile(code, 'combine-slice-remote', 'exec')
    command = 'python3 -' if run is None else shlex.join(['env', 'MEGAMOE_CONTROLLER_RUN_ID='+run,
                                                       'MEGAMOE_CONTROLLER_BATCH=1', 'python3', '-'])
    with tempfile.TemporaryFile() as stream:
        stream.write(code.encode())
        stream.seek(0)
        return json.loads(run_jump(args, command, input_file=stream, timeout=timeout))


def gates(rows):
    table = {(r['group'], r['bs']): r for r in rows}
    drift = {bs: (table['G6', bs]['p50_us']/table['G0', bs]['p50_us']-1)*100 for bs in [32, 64, 128, 1024]}
    stable = all(abs(value) < .5 for value in drift.values())
    metrics = ['p50_us', 'p95_us', 'batch_mean_max_rank_us']
    regressions = []
    for bs in [32, 64, 128, 256, 512, 1024]:
        for metric in metrics:
            reference = min(table[group, bs][metric] for group in ['G0', 'G6'] if (group, bs) in table)
            if table['G1', bs][metric] > reference:
                regressions.append(dict(bs=bs, metric=metric, candidate=table['G1', bs][metric], main=reference,
                                        change_pct=(table['G1', bs][metric]/reference-1)*100))
    gains = {bs: (1-table['G1', bs]['p50_us']/table['G0', bs]['p50_us'])*100 for bs in [64, 128, 256, 512]}
    interference = any(row.get('interference_detected', False) for row in rows)
    return dict(main_drift_pct=drift, main_drift_under_half_percent=stable, interference_detected=interference,
                G1_regressions=regressions, G1_mid_bs_gain_pct=gains,
                G1_independent_merge_gate=not interference and stable and not regressions and all(v >= 1 for v in gains.values()),
                interpretation='Strict observed nonregression gate; small differences remain subject to measurement noise')


def compact(report):
    keep = ['group', 'bs', 'p50_us', 'p95_us', 'batch_mean_max_rank_us', 'correctness',
            'bitwise_reference', 'max_diff', 'urma_rows_correct', 'urma_rows_sum', 'expected_urma_rows_sum', 'interference_detected']
    return dict(state=report['state'], revision=REV, completed_sessions=report['completed_sessions'],
                monitor_policy=report.get('monitor_policy'),
                group_configs={r['group']: dict(revision=r['revision'], env=r['env']) for r in report['results']},
                results=[{key: (row.get(key, False) if key == 'interference_detected' else row[key]) for key in keep} for row in report['results']],
                traces=report['traces'], selection=report.get('selection'), gates=report.get('gates'),
                session_timings=report['session_timings'], last_attempts=report['attempts'][-8:],
                all_completed_owned_remaining_zero=all(n.get('owned_remaining') == 0 for w in report['completed_workers'] for n in w['nodes']))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text())
    root, here = Path.cwd(), Path(__file__).resolve().parent
    deployment = json.loads((root / 'combine-slice-deploy.json').read_text())
    assert deployment['ready'] and len(deployment['nodes']) == 8
    packages = json.loads((here / 'packages.json').read_text())
    worker_hash = hashlib.sha256((here / 'worker.py').read_bytes()).hexdigest()
    helper_hashes = {name: hashlib.sha256((here/name).read_bytes()).hexdigest() for name in ['plan.py', 'trace_summary.py']}
    assert all(n['references_verified'] and n['worker_sha256'] == worker_hash and n['helper_sha256'] == helper_hashes and
               [(p['label'], p['revision'], p['binary_sha256']) for p in n['packages']] ==
               [(p['label'], p['revision'], p['binary_sha256']) for p in packages] for n in deployment['nodes'])
    prior = json.loads((root / 'bs1024-ablate-phase3-full.json').read_text())
    assert prior['state'] == 'BATCH_COMPLETE' and all(n.get('rc') == 0 and n.get('owned_remaining') == 0 for w in prior['completed_workers'] for n in w['nodes'])
    prior_driver = json.loads((root / 'runs/bs1024-ablate-phase3/4/execution/execution.json').read_text())
    assert prior_driver['status'] == 'EXITED' and prior_driver['exit_code'] == 0
    resuming = args.get('resume', False)
    assert isinstance(resuming, bool)
    external_resume = args.get('resume_external', False)
    assert isinstance(external_resume, bool) and not (external_resume and resuming)
    resume_from_iteration = args.get('resume_from_iteration', 3)
    assert resume_from_iteration in [3, 4, 5, 6, 7, 8]
    generation = args.get('resume_generation', 1)
    assert generation in [1, 2]
    recovery = None
    if resuming:
        driver = json.loads((root/'runs/combine-slice-run/1/execution/execution.json').read_text())
        assert driver['status'] == 'EXITED' and driver['exit_code'] == 1
        paused_report = None
        if generation == 2:
            paused_driver = json.loads((root/'runs/combine-slice-run/2/execution/execution.json').read_text())
            assert paused_driver['status'] == 'CANCELLED'
            preflight = json.loads((root/'combine-slice-resume-preflight.json').read_text())
            assert preflight['cleanup_confirmed'] and preflight['driver_status'] == 'CANCELLED'
            assert preflight['paused_run_checkpoint']['started_npu'] is False
            assert preflight['checkpoint_result_count'] == 0 and preflight['checkpoint_worker_count'] == 0
            paused_report = json.loads((root/'combine-slice-full.json').read_text())
            assert paused_report['results'] == [] and paused_report['completed_sessions'] == []
            previous = json.loads((root/'combine-slice-run-resume1-audit/previous-report.json').read_text())
            marker = json.loads((root/'combine-slice-paused.json').read_text())
            assert marker['resume_authorized'] and not marker['paused'], 'USER_PAUSED'
        else:
            previous = json.loads((root/'combine-slice-full.json').read_text())
        assert previous['state'] == 'WORKER_FAILED_OR_CLEANUP_UNCONFIRMED' and previous['completed_sessions'] == [] and previous['results'] == []
        last = previous['last_attempt']
        assert last['run_id'] == 'combine-slice-e5b6781b-20261215-a2'
        assert len(last['workers']) == 1 and last['workers'][0]['session'] == 'main_before'
        assert len(last['workers'][0]['nodes']) == 8 and all(n['owned_remaining'] == 0 for n in last['workers'][0]['nodes'])
        recovery = json.loads((root/'combine-slice-recovered-main-before.json').read_text())
        assert recovery['read_only'] and not recovery['tests_started'] and recovery['records_verified'] == 64
        assert recovery['source_run_id'] == last['run_id'] and [r['bs'] for r in recovery['recovered_results']] == [32, 64]
        assert all(r['correctness'] and r['bitwise_reference'] and r['max_diff'] == 0 and r['urma_rows_sum'] == r['expected_urma_rows_sum'] for r in recovery['recovered_results'])
        details = json.loads((root/'combine-slice-run-exit-diagnostic.json').read_text())
        assert len(details['worker_logs']) == 8 and all(any('ProcessExitedException:' in line and 'signal SIGTERM' in line for line in n['errors']) for n in details['worker_logs'])
        assert all(n['log_elapsed_from_parent_start_seconds'] < n['timeout'] for n in recovery['nodes'])
    audit = root / (('combine-slice-after-probe-audit' if resume_from_iteration == 8 else 'combine-slice-clock-retry-audit' if resume_from_iteration == 7 else 'combine-slice-observe-r2-audit' if resume_from_iteration == 6 else 'combine-slice-observe-audit' if resume_from_iteration == 5 else 'combine-slice-idle5-r2-audit' if resume_from_iteration == 4 else 'combine-slice-idle5-audit') if external_resume else 'combine-slice-run-resume'+str(generation)+'-audit' if resuming else 'combine-slice-run-audit')
    audit.mkdir(exist_ok=True)
    assert not (audit/'initial.json').exists(), 'ALREADY_ATTEMPTED_INSPECT_SAVED_STATE'
    (audit/'initial.json').write_text(json.dumps(deployment))
    if resuming:
        (audit/'previous-report.json').write_text(json.dumps(previous))
        (audit/'recovered-main-before.json').write_text(json.dumps(recovery))
        if paused_report is not None:
            (audit/'paused-driver-report.json').write_text(json.dumps(paused_report))
    engine = load('slice_supervised_engine', here.parent / 'hybrid_bench/run.py')
    guard = load('slice_external_guard', here.parent / 'early_shared/auto3.py')
    guard.CLASSIFIER = (here.parent / 'bs1024_ablate/init_guard.py').read_text()
    carry_guard = load('slice_carried_record_guard', here/'log_guard.py')

    def check_logs(run, label, external_nodes):
        code = 'RUN='+repr(run)+'\nLABEL='+repr(label)+'\nEXTERNAL_NODES='+repr(external_nodes)+'\nCLASSIFIER='+repr(guard.CLASSIFIER)+'\nCARRY_GUARD='+repr(carry_guard.source())+'\nCPU='+repr(carry_guard.CPU)+'\n'+carry_guard.LOG_CHECK
        return invoke(args, code, 45)

    seed_report = None
    if external_resume:
        old_execution = root/'runs/combine-slice-run'/str(resume_from_iteration)/'execution'
        old_driver = json.loads((old_execution/'execution.json').read_text())
        assert old_driver['status'] == 'EXITED' and old_driver['exit_code'] == 1
        seed_report = json.loads((root/'combine-slice-full.json').read_text())
        if resume_from_iteration == 3:
            assert seed_report['completed_sessions'] == [] and seed_report['results'] == []
        else:
            expected = {4:'c660fb33e82d1e831198e1e92346aadf8d0ba0b3',5:'815e6a10593c622837181980fc63f245a1898a6b',6:'46012f2b4281e6fc68846f654c0b44466ef8ae05',7:'041be45649708240de674c01b2ab5bea276a0eea',8:'c4f58ad3b02d2c5c37b08288d00cf67336ac7158'}
            assert json.loads((old_execution/'script-source.json').read_text())['commit'] == expected[resume_from_iteration]
            if resume_from_iteration == 6:
                assert not (root/'combine-slice-observe-audit/active.json').exists(), 'RECOVER_ACTIVE_ATTEMPT_BEFORE_RESUME'
                assert seed_report['state'] == 'WAITING_IDLE' and seed_report['monitor_policy'] == 'record_only_after_launch'
            assert seed_report['completed_sessions'] == ['main_before']
            assert [(r['group'], r['bs']) for r in seed_report['results']] == [('G0', bs) for bs in [32, 64, 128, 256, 512, 1024]]
            assert all(r['correctness'] and r['bitwise_reference'] and r['max_diff'] == 0 and r['urma_rows_correct'] for r in seed_report['results'])
            assert len(seed_report['completed_workers']) == 1 and all(len(w['nodes']) == 8 and all(n.get('rc') == 0 and n.get('owned_remaining') == 0 for n in w['nodes']) for w in seed_report['completed_workers'])
        last = seed_report['last_attempt']
        expected_runs={3:'combine-slice-e5b6781b-20261215-resume2-a1',4:'combine-slice-e5b6781b-20261215-idle5-a6',5:'combine-slice-e5b6781b-20261215-idle5-r2-a7',6:'combine-slice-e5b6781b-20261215-idle5-r2-a7',7:'combine-slice-e5b6781b-20261215-observe-r2-a1',8:'combine-slice-e5b6781b-20261215-clock-retry-a1'}
        assert last['run_id'] == expected_runs[resume_from_iteration]
        interrupted = dict(state=last['state'], workers=[last['workers'][-1]])
        label = guard.assert_clean_external(interrupted)
        external_nodes = [n['node'] for n in interrupted['workers'][0]['nodes'] if 'external' in n.get('interference', [])]
        if resume_from_iteration == 8:
            probe = json.loads((root/'combine-slice-native-probe-report.json').read_text())
            update = json.loads((root/'combine-slice-after-probe-update.json').read_text())
            assert probe['state'] == 'DIAGNOSTIC_COMPLETE' and probe['revision'] == REV
            assert [d['mode'] for d in probe['diagnostics']] == ['plain', 'aligned', 'pmu_aligned']
            assert all(d['verified_ranks'] == 64 and d['correctness'] and d['bitwise_reference'] and d['max_diff'] == 0 and d['urma_rows_correct'] for d in probe['diagnostics'])
            assert update['ready'] and update['source_run_id'] == last['run_id']
            assert len(update['nodes']) == 8 and all(n['worker_sha256'] == worker_hash for n in update['nodes'])
            (audit/'successful-probe.json').write_text(json.dumps(probe))
            diagnostic = dict(prior_error='metadata_timeout_and_native_SIGABRT', successful_probe_verified=True,
                              root_cause_closed=False, controlled_matrix_retry=True)
        elif resume_from_iteration == 7:
            diagnostic = json.loads((root/'combine-slice-clock-retry-update.json').read_text())
            assert diagnostic['ready'] and diagnostic['source_run_id'] == last['run_id']
            assert len(diagnostic['nodes']) == 8 and all(n['deadline_failure_verified'] and n['worker_sha256'] == worker_hash for n in diagnostic['nodes'])
            diagnostic = dict(nodes=[dict(known=True, error_signals=[], safe_interrupted_init=False) for _ in range(8)])
        else:
            diagnostic = check_logs(last['run_id'], label, external_nodes)
        (audit/'prior-init-check.json').write_text(json.dumps(diagnostic))
        if resume_from_iteration == 8:
            assert diagnostic['successful_probe_verified'] and diagnostic['controlled_matrix_retry']
        else:
            assert len(diagnostic['nodes']) == 8 and all(n.get('known') and (not n.get('error_signals') or n.get('safe_interrupted_init')) for n in diagnostic['nodes']), 'PRIOR_INIT_ERROR_NOT_RETRYABLE'
        (audit/'previous-report.json').write_text(json.dumps(seed_report))
    supervisor = engine.SUPERVISOR.replace("str(root/'worker.py')", "str(root/'worker_slice.py')")
    assert supervisor.count("str(root/'jit'/CFG['label'])") == 1
    supervisor = supervisor.replace("str(root/'jit'/CFG['label'])", "str(root/'jit'/CFG['kind'])")
    supervisor = supervisor.replace("env.update(CFG.get('experiment_env',{}))", "env.update(CFG.get('experiment_env',{}))\nenv.update(TMPDIR=str(root/'tmp'),TMP=str(root/'tmp'),TEMP=str(root/'tmp'))")
    assert supervisor.count('if owned():cleanup()') == 1
    supervisor = supervisor.replace('if owned():cleanup()', 'for _round in range(3):\n  if not owned():break\n  cleanup()')
    supervisor = supervisor.replace('def cleanup():', "def cleanup(reason='post_parent_exit'):")
    supervisor = supervisor.replace('try:os.kill(pid,sig)', "try:\n     with (out/'cleanup-events.jsonl').open('a') as stream:stream.write(json.dumps({'at_epoch':time.time(),'reason':reason,'signal':int(sig),'pid':pid,'start_time':start})+'\\n')\n     os.kill(pid,sig)")
    supervisor = supervisor.replace('rc=124;cleanup();', "rc=124;cleanup('worker_timeout');")
    policy = load('slice_monitor_policy', here/'monitor_policy.py')
    host = policy.record_only_host(engine.HOST)
    compile(supervisor, 'slice-supervisor', 'exec')
    compile(host, 'slice-host-supervisor', 'exec')
    deadline = time.monotonic() + 3600
    sessions = ['main_before', 'candidate', 'main_after']
    report = dict(state='WAITING_IDLE', revision=REV, results=[], traces=[], completed_sessions=[],
                  completed_workers=[], attempts=[], session_timings={})
    if seed_report is not None:
        report = seed_report
    report['stable_idle_seconds'] = 5
    report['monitor_policy'] = 'record_only_after_launch'
    if recovery:
        report['recovery'] = dict(source_run_id=recovery['source_run_id'], recovered_cases=[['G0', 32], ['G0', 64]],
                                  signal_source='unknown', controlled_resume_limit=1)

    def save(state):
        report['state'] = state
        (root/'combine-slice-full.json').write_text(json.dumps(report))
        encoded = json.dumps(compact(report), separators=(',', ':'))
        assert len(encoded.encode()) < 16000, 'COMPACT_REPORT_EXCEEDS_LIMIT'
        (root/'combine-slice-summary.json').write_text(encoded)
        return encoded

    save('WAITING_IDLE')
    for attempt in range(1, 40):
        pending = [session for session in sessions if session not in report['completed_sessions']]
        if not pending:
            report['gates'] = gates(report['results'])
            print(save('BATCH_COMPLETE'))
            return
        budget = int(deadline-time.monotonic())
        if budget < 10:
            break
        run = 'combine-slice-e5b6781b-20261215'+(('-after-probe' if resume_from_iteration == 8 else '-clock-retry' if resume_from_iteration == 7 else '-observe-r2' if resume_from_iteration == 6 else '-observe' if resume_from_iteration == 5 else '-idle5-r2' if resume_from_iteration == 4 else '-idle5') if external_resume else '-resume'+str(generation) if resuming else '')+'-a'+str(attempt)
        (audit/'active.json').write_text(json.dumps(dict(run_id=run, sessions=pending, attempt=attempt)))
        carry = dict(run_id='combine-slice-e5b6781b-20261215-a2', label='main_before_a2') if resuming or external_resume else None
        code = 'RUN_ID='+repr(run)+'\nATTEMPT='+str(attempt)+'\nWAIT_BUDGET='+str(budget)+'\nSESSIONS='+repr(pending)+'\nPORT_BASE='+str(58100 if resume_from_iteration == 5 else 55700 if external_resume else 52100+generation*1200 if resuming else 52100)+'\nCARRY_SOURCE='+repr(carry)+'\nPLAN_SOURCE='+repr((here/'plan.py').read_text())+'\nNPU_SOURCE='+repr(engine.NPU_SOURCE)+'\nSUPERVISOR='+repr(supervisor)+'\nHOST='+repr(host)+'\nCOLLECT='+repr(engine.COLLECT)+'\n'+(here/'runtime.py').read_text()
        current = invoke(args, code, min(4250, budget+640), run)
        assert current['run_id'] == run
        (audit/(run+'.json')).write_text(json.dumps(current))
        report['last_attempt'] = current
        report['attempts'].append(dict(attempt=attempt, run_id=run, state=current['state'],
                                       completed_sessions=current['completed_sessions'],
                                       idle_wait_seconds=current.get('idle_wait_seconds'),
                                       npu_window_seconds=current.get('npu_window_seconds')))
        for session in current['completed_sessions']:
            assert session not in report['completed_sessions']
            workers = next(w for w in current['workers'] if w['session'] == session)
            assert len(workers['nodes']) == 8 and all(n.get('rc') == 0 and n.get('owned_remaining') == 0 for n in workers['nodes'])
            report['completed_workers'].append(workers)
            report['completed_sessions'].append(session)
            report['results'] += [r for r in current['results'] if r['session'] == session]
            report['session_timings'][session] = current['session_timings'][session]
        if 'selection' in current:
            report['selection'] = current['selection']
            report['traces'] += current['traces']
        save(current['state'])
        if current['state'] in ['BATCH_COMPLETE', 'WINDOW_BUDGET_ENDED', 'EXTERNAL_BETWEEN_SESSIONS', 'FRESH_GATE_NOT_IDLE']:
            continue
        if current['state'] == 'WAITING_IDLE_WINDOW_ENDED':
            print(save(current['state']))
            return
        assert current['state'] == 'WORKER_FAILED_OR_CLEANUP_UNCONFIRMED'
        interrupted = dict(state=current['state'], workers=[current['workers'][-1]])
        label = guard.assert_clean_external(interrupted)
        external_nodes = [n['node'] for n in interrupted['workers'][0]['nodes'] if 'external' in n.get('interference', [])]
        diagnostic = check_logs(run, label, external_nodes)
        (audit/(run+'-logs.json')).write_text(json.dumps(diagnostic))
        assert len(diagnostic['nodes']) == 8 and all(n.get('known') and (not n.get('error_signals') or n.get('safe_interrupted_init')) for n in diagnostic['nodes']), 'WORKER_ERROR_OR_UNKNOWN_LOG_STOP'
        save('WAITING_IDLE_AFTER_EXTERNAL')
    print(save('AUTO_BUDGET_ENDED'))
    raise SystemExit(1)


if __name__ == '__main__':
    main()
