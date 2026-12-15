"""Jump-host batch controller. Constants and existing supervised engine are injected by run.py."""
import concurrent.futures
import importlib.util
import json
import pathlib
import shlex
import statistics
import subprocess
import sys
import time

exec(PLAN_SOURCE)
HOSTS = ['7.248.102.' + str(57 + i) for i in range(8)]
cache = pathlib.Path('/tmp/combine-slice-e5b6781b-run')
cache.mkdir(exist_ok=True)
checkpoint = cache / (RUN_ID + '.json')
controller = cache / (RUN_ID + '-controller.json')
checker = cache / 'check_npu_status.py'
checker.write_text(NPU_SOURCE)
inventory = {'version': 1, 'defaults': {'user': 'root', 'port': 22, 'devices': list(range(8)),
             'connect_timeout_seconds': 5, 'probe_timeout_seconds': 12},
             'environments': [{'name': f'pod-{i}', 'host': host} for i, host in enumerate(HOSTS)]}
inv = cache / 'env_list.json'
inv.write_text(json.dumps(inventory))
spec = importlib.util.spec_from_file_location('slice_npu_status', checker)
npu = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = npu
spec.loader.exec_module(npu)
targets = npu.load_config(str(inv))


def occupancy():
    return npu.check_targets(targets, max_workers=8)


def remote(node, code, timeout=45, container=False):
    command = shlex.join(['docker', 'exec', '-i', 'deepep_test', '/usr/local/python3.12.13/bin/python3', '-B', '-']) if container else 'python3 -'
    result = subprocess.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
                             'root@' + HOSTS[node], command], input=code, text=True,
                            capture_output=True, timeout=timeout)
    assert result.returncode == 0, 'REMOTE_QUERY_FAILED_NODE_' + str(node)
    return json.loads(result.stdout.strip().splitlines()[-1])


report = dict(run_id=RUN_ID, revision=REV, started_npu=False, results=[], traces=[],
              completed_sessions=[], workers=[], state='WAITING_IDLE', idle_wait_budget_seconds=WAIT_BUDGET,
              stable_idle_seconds=5, monitor_policy='record_only_after_launch')


def save(state):
    report['state'] = state
    checkpoint.write_text(json.dumps(report))
    controller.write_text(json.dumps({'run_id': RUN_ID, 'state': state, 'updated_at_epoch': time.time()}))


save('WAITING_IDLE')
start = time.monotonic()
deadline = start + WAIT_BUDGET
idle_since = None
snapshot = {}
polls = 0
while time.monotonic() < deadline:
    tick = time.monotonic()
    snapshot = occupancy()
    polls += 1
    if snapshot.get('safe_to_use'):
        if idle_since is None:
            idle_since = time.monotonic()
        if time.monotonic() - idle_since >= 5:
            break
    else:
        idle_since = None
    time.sleep(min(max(0, 5-(time.monotonic()-tick)), max(0, deadline-time.monotonic())))
report.update(idle_polls=polls, idle_wait_seconds=round(time.monotonic()-start, 2),
              occupancy_checked_at=snapshot.get('checked_at'))
if idle_since is None or time.monotonic()-idle_since < 5:
    save('WAITING_IDLE_WINDOW_ENDED')
elif not occupancy().get('safe_to_use'):
    save('FRESH_GATE_NOT_IDLE')
else:
    report['started_npu'] = True
    window_start = time.monotonic()
    window_end = window_start + 570
    for number, session in enumerate(SESSIONS):
        remaining = int(window_end-time.monotonic()) - 25
        if remaining < 45:
            save('WINDOW_BUDGET_ENDED')
            break
        # Keep the candidate session intact instead of killing it midway through G1..G5.
        if number and remaining < {'main_before': 150, 'candidate': 500, 'main_after': 140}[session]:
            save('WINDOW_BUDGET_ENDED')
            break
        if number:
            snapshot = occupancy()
            report.setdefault('between_session_occupancy', []).append(dict(session=session, safe_to_use=snapshot.get('safe_to_use'), checked_at=snapshot.get('checked_at')))
        kind = 'candidate' if session == 'candidate' else 'main'
        revision = REV if kind == 'candidate' else MAIN
        label = session + '_a' + str(ATTEMPT)
        save('NPU_RUNNING_' + session)

        def launch(node):
            root = '/dev/shm/combine-slice-e5b6781b-node' + str(node)
            cfg = dict(node=node, root=root, source=root+'/'+kind+'-'+revision[:7]+'/src',
                       data='/dev/shm/'+RUN_ID+'-node'+str(node), label=label, revision=revision,
                       run_id=RUN_ID, session=session, sizes=SIZES, kind=kind,
                       experiment_env={}, port=PORT_BASE+ATTEMPT*4+number, timeout=min(500, remaining))
            if session == 'main_before' and CARRY_SOURCE:
                cfg['carry_from'] = CARRY_SOURCE
            code = 'CFG='+repr(cfg)+'\nSUPERVISOR='+repr(SUPERVISOR)+'\n'+HOST
            try:
                return remote(node, code, timeout=cfg['timeout']+65)
            except Exception as error:
                return dict(node=node, error_type=type(error).__name__, owned_remaining=None)

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            states = list(pool.map(launch, range(8)))
        report['workers'].append(dict(session=session, label=label, nodes=states))
        if any(n.get('rc') != 0 or n.get('owned_remaining') != 0 for n in states):
            save('WORKER_FAILED_OR_CLEANUP_UNCONFIRMED')
            break
        interference_detected = any(n.get('interference') or n.get('interference_events') for n in states)

        def collect(node):
            return remote(node, 'DATA='+repr('/dev/shm/'+RUN_ID+'-node'+str(node))+
                          '\nLABEL='+repr(label)+'\nINDEX='+str(node)+'\n'+COLLECT, timeout=90, container=True)

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            records = sum(list(pool.map(collect, range(8))), [])
        assert sorted(r['rank'] for r in records) == list(range(64))
        assert all(r['complete'] and r['revision'] == revision and r['session'] == session for r in records)
        assert all(c['urma_rows'] == c['expected_urma_rows'] for r in records for c in r['cases']), 'COLLECTED_URMA_ROWS_MISMATCH'
        cases = [(name, bs) for name, _, sizes in matrix(session) for bs in sizes]
        if session == 'candidate':
            selection = records[0]['selection']
            assert all(r['selection'] == selection for r in records), 'G5_SELECTION_DIFFERS'
            report['selection'] = selection
            if selection['run']:
                cases += [('G5', bs) for bs in SIZES]
            else:
                report['G5_state'] = 'SKIPPED_NO_CLEAR_GAIN'
        assert all(sorted((c['group'], c['bs']) for c in r['cases']) == sorted(cases) for r in records)
        for name, bs in cases:
            row = aggregate(records, name, bs)
            row.update(revision=revision, session=session, capacity=1024 if bs > 512 else 512,
                       interference_detected=interference_detected,
                       env=next(c['env'] for c in records[0]['cases'] if c['group'] == name and c['bs'] == bs))
            report['results'].append(row)
        if session == 'candidate':
            assert all(len(r['traces']) == 4 for r in records)
            for group_name in ['G1', 'G4']:
                for bs in [32, 64]:
                    traces = [next(t for t in r['traces'] if t['group'] == group_name and t['bs'] == bs) for r in records]
                    assert all(t['correctness'] and t['timer_output_bitwise_equal'] and t['urma_rows'] == t['expected_urma_rows'] for t in traces)
                    starts = [t['families']['KERNEL_TIMING']['first_us'] for t in traces]
                    ends = [t['families']['KERNEL_TIMING']['last_us'] for t in traces]
                    submit = max(t['families']['AIV_COMBINE_URMA_SEND']['last_us'] for t in traces)
                    reduce = max(t['families']['AIV_REDUCE_ISSUE']['last_us'] for t in traces)
                    names = ['AIV_METADATA', 'AIC_METADATA_WAIT', 'AIC_GMM2_WAIT', 'AIV_COMBINE_URMA_SEND',
                             'AIV_COMBINE_CQE_WAIT', 'AIV_FINAL_REDUCE_POLL', 'AIC_END_SYNC']
                    report['traces'].append(dict(group=group_name, bs=bs, captures_per_rank=1,
                        interference_detected=interference_detected,
                        warmups_timer1=10, correctness=True, timer_output_bitwise_equal=True,
                        span_us=max(ends)-min(starts), last_urma_submit_us=submit,
                        last_reduce_issue_end_us=reduce, submit_to_reduce_us=reduce-submit,
                        reduce_to_end_us=max(ends)-reduce,
                        max_clock_error_bound_us=max(t['clock_error_bound_us'] for t in traces),
                        family_medians_us={name: statistics.median(t['families'].get(name, {}).get('max_lane_sum_us', 0) for t in traces) for name in names}))
        report.setdefault('session_timings', {})[session] = dict(
            max_ready_seconds=max(r['ready_seconds'] for r in records),
            max_elapsed_seconds=max(r['elapsed_seconds'] for r in records),
            timing_retry_count=sum(len(r.get('timing_retries', [])) for r in records),
            max_clock_align_lead_us=max(c.get('clock_align_lead_us', 200000) for r in records for c in r['cases']),
            communicator_initializations_per_rank=1, urma_roots_per_rank=2, weight_transform_sets=1)
        report['completed_sessions'].append(session)
        save('CONTINUING')
    else:
        save('BATCH_COMPLETE')
    report['npu_window_seconds'] = round(time.monotonic()-window_start, 2)
    report['all_completed_owned_remaining_zero'] = all(n.get('owned_remaining') == 0 for w in report['workers'] for n in w['nodes'])
    save(report['state'])
    # One cooldown for the entire bounded multi-session batch, after releasing all devices.
    time.sleep(60)
print(json.dumps(report, separators=(',', ':')))
