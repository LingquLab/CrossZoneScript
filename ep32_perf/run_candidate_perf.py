"""Guarded EP32 BS32 Dispatch correctness + performance runner (finish-on-runtime-foreign policy)."""
import pathlib, json, runpy, uuid, hashlib, inspect, concurrent.futures, traceback, time, sys, re

HOSTS = ['90.90.93.83', '90.90.93.86']
BASE_SHA = '31d90d6d40fa5d4fc886153bb7749eef62c0cc4c0065adfa65d84e0d5de7b4a4'
XML_HASHES = {
    '90.90.93.83': '9e787f4ea57f96872ff9167f4fc73ca121f0a9a8a4037d291c894c8167768392',
    '90.90.93.86': '153493334822990d6b831c306d08b57d38fca8a35dcdd9f2b340dadc5ef94e89',
}
REQUIRED_CONFIG = {
    'B': 32, 'M': 32, 'H': 3584, 'num_topk': 8,
    'num_experts': 384, 'dtype': 'fp8', 'fp8_scale_dtype': 'int32',
}
EXPECTED_ROUTE_SHA = '06c289d08a9baa2c92ede587578a66862c25ab2fdddb836c5837d3bca95fda25'

OCCUPANCY_PROBE_CODE = r"""import pathlib, json, os, importlib.util, sys
live_tagged = []
for p in pathlib.Path('/proc').iterdir():
    if not p.name.isdigit() or int(p.name) == os.getpid():
        continue
    try:
        env = (p / 'environ').read_bytes().split(b'\0')
        matches = [x.decode('utf-8', 'replace') for x in env if x.startswith(b'DEEPEP_CANN93_EXPERIMENT=')]
        if matches:
            fields = (p / 'stat').read_text().rsplit(')', 1)[1].split()
            if fields[0] != 'Z':
                live_tagged.append({'pid': int(p.name), 'state': fields[0], 'tag': matches[0].split('=', 1)[1][:32]})
    except OSError:
        continue
gpath = pathlib.Path('/root/deepep-test-validation/native-opt93-2609-correctness-b98a0237c036/private-guard/guard.py')
if not gpath.is_file():
    gpath = pathlib.Path(BASE_GUARD)
spec = importlib.util.spec_from_file_location('ro_idle_probe', str(gpath))
g = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = g
spec.loader.exec_module(g)
val = g.snapshot(owner=None, budget=8)
cards = val.get('cards', [])
occ = {
    'available': val.get('available') is True and len(cards) == 16,
    'reason': val.get('reason'),
    'verified_cards': sum(c.get('verified') is True for c in cards),
    'occupied_cards': [c['card'] for c in cards if c.get('foreign_pids') or c.get('identity_unverifiable_pids')],
    'occupied_pid_count': len({pid for c in cards for pid in c.get('foreign_pids', [])}),
    'unknown_pid_count': len({pid for c in cards for pid in c.get('identity_unverifiable_pids', [])}),
}
print(json.dumps({'live_experiment_procs': live_tagged[:16], 'occupancy': occ}))
"""


def load_args():
    files = pathlib.Path(__file__).resolve().parent
    arg_file = files.parent.parent / 'args.json'
    if arg_file.is_file():
        return json.loads(arg_file.read_text(encoding='utf-8'))
    if len(sys.argv) > 1:
        return json.loads(sys.argv[1])
    return {}


def compute_delta(cand, ctrl, cand_quality='exclusive', ctrl_quality='exclusive'):
    """Compute candidate vs control latency delta and explicit comparability tag."""
    if not cand or not ctrl:
        return None
    exclusive = (cand_quality == 'exclusive' and ctrl_quality == 'exclusive')
    metrics = {}
    for k in ('mean_kernel_us', 'p50_kernel_us', 'p90_kernel_us', 'p99_kernel_us',
              'median_rank_mean_kernel_us', 'max_rank_mean_kernel_us'):
        cv = cand.get(k)
        bv = ctrl.get(k)
        if isinstance(cv, (int, float)) and isinstance(bv, (int, float)) and bv > 0:
            diff = cv - bv
            pct = (diff / bv) * 100.0
            metrics[k] = {
                'candidate_us': round(cv, 3),
                'control_us': round(bv, 3),
                'delta_us': round(diff, 3),
                'delta_pct': round(pct, 2),
                'speedup_x': round(bv / cv, 4) if cv > 0 else None,
            }
    return {
        'candidate_sample_quality': cand_quality,
        'control_sample_quality': ctrl_quality,
        'comparable_exclusive': exclusive,
        'warning': None if exclusive else 'CONTENDED_NOT_EXCLUSIVE_COMPARABLE',
        'metrics': metrics,
    }


def validate_perf_report(report, expected_warmup, expected_iters, expected_tail, expected_num_tokens=32):
    """Strictly verify correctness + performance contract for one rank-0 report (M=B=expected_num_tokens)."""
    if not isinstance(report, dict):
        return False, None
    results = report.get('results') or []
    if not (
        report.get('status') == 'completed'
        and report.get('world_size') == 32
        and report.get('case_count') == 1
        and report.get('result_count') == 1
        and report.get('all_results_explicitly_passed') is True
        and report.get('skip_check') is False
        and report.get('skip_perf_test') is False
        and report.get('trace_ops') is False
        and report.get('seed') == 20261128
        and len(results) == 1
    ):
        return False, None
    row = results[0]
    cfg = row.get('config') or {}
    required = dict(REQUIRED_CONFIG, B=expected_num_tokens, M=expected_num_tokens)
    route_sha = row.get('route_sha256')
    if expected_num_tokens == 32:
        route_ok = route_sha == EXPECTED_ROUTE_SHA
    else:
        route_ok = isinstance(route_sha, str) and bool(re.fullmatch(r'[0-9a-f]{64}', route_sha))
    correctness_ok = (
        row.get('route') == 'normal'
        and row.get('correctness') == 'passed'
        and all(cfg.get(k) == val for k, val in required.items())
        and route_ok
        and row.get('perf_enabled') is True
        and row.get('warmup') == expected_warmup
        and row.get('num_iters') == expected_iters
        and row.get('perf_tail') == expected_tail
    )
    disp = row.get('dispatch')
    expected_samples = 32 * (expected_tail if expected_tail else expected_iters)
    perf_ok = (
        isinstance(disp, dict)
        and disp.get('measurement') == 'kernel_duration_us'
        and disp.get('kernel_samples') == expected_samples
        and isinstance(disp.get('mean_kernel_us'), (int, float))
        and disp.get('mean_kernel_us') > 0
    )
    return bool(correctness_ok and perf_ok), disp


def _run_one_attempt(
    label, series, state, m, deployment, co,
    shared, opt_assets, perf_assets, guard_files, guard_hashes, guard_policy_sha,
    build_rows, pins, wheel_hashes, warmup, num_iters, perf_tail,
    status_file, overall_state,
):
    pin = next(v for v in pins['candidates'] if v['label'] == label)
    revision = pin['revision']
    receipts = {}
    for row in build_rows:
        assert row['result']['status'] == 'ALL_THREE_FRESH_CANN93_CPU_PASS' and row['result']['protected_state_unchanged'] is True
        found = [v for v in row['result']['candidates'] if v['label'] == label]
        assert len(found) == 1 and found[0]['revision'] == revision
        receipts[row['host']] = found[0]
    assert receipts[HOSTS[0]]['CPU']['bundled_libraries'] == receipts[HOSTS[1]]['CPU']['bundled_libraries']
    expected_wheels = wheel_hashes[label]

    tag = uuid.uuid4().hex[:12]
    name = 'native-opt93-' + label + '-perf-' + tag
    archive = series / name
    archive.mkdir()
    root = '/root/deepep-test-validation/' + name
    claim = series / ('native-opt93-' + label + '-perf-' + tag + '.json')
    with claim.open('x', encoding='utf-8') as f:
        json.dump({
            'status': 'CPU_PREPARING', 'label': label, 'tag': tag,
            'archive': str(archive), 'root': root, 'device_launch': False,
            'policy': 'finish_on_runtime_foreign',
        }, f)

    agents = {x['host']: dict(x['result']) for x in deployment}
    cpu_script = (opt_assets / 'candidate_cpu_identity.py').read_text(encoding='utf-8')
    guard_entry = (shared / 'guard_entry_template.py').read_text(encoding='utf-8')
    prepare = (perf_assets / 'perf_prepare_remote.py').read_text(encoding='utf-8')

    def prepare_host(h):
        v = receipts[h]
        assert v['status'] == 'FRESH_CANN93_NATIVE_RUNTIME_CPU_PASS' and v['wheel_sha256'] == expected_wheels[h]
        vals = {
            'RUN_ROOT': root, 'LABEL': label, 'REVISION': revision, 'EXPECTED': v,
            'WHEEL_SHA': expected_wheels[h], 'XML_HASH': XML_HASHES[h],
            'BASE_GUARD': agents[h]['guard'], 'CPU_SCRIPT': cpu_script,
            'GUARD_ENTRY': guard_entry, 'NODE_RANK': HOSTS.index(h), 'NONCE': tag,
            'BASE_SHA': BASE_SHA, 'GUARD_POLICY_SHA': guard_policy_sha,
            'AGENT_PYTHON': agents[h]['agent_python'],
            'GUARD_FILES': guard_files, 'GUARD_HASHES': guard_hashes,
            'WARMUP': warmup, 'NUM_ITERS': num_iters, 'PERF_TAIL': perf_tail,
        }
        code = ''.join((k + '=' + repr(value) + '\n' for k, value in vals.items())) + prepare
        return {'host': h, 'result': m['remote'](h, code, 200)}

    prepared = []
    configs = {}
    error = None
    execution = None
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            prepared = list(pool.map(prepare_host, HOSTS))
        (archive / 'cpu-preflight.json').write_text(json.dumps(prepared, indent=2), encoding='utf-8')
        for row in prepared:
            h = row['host']
            v = row['result']
            agents[h]['guard'] = v['guard']
            agents[h]['sha256'] = v['guard_sha256']
            configs[h] = {
                'argv': ['/bin/bash', '--noprofile', '--norc', v['launcher']],
                'cwd': root, 'environment': {}, 'nonce': tag,
                'agent_python': agents[h]['agent_python'],
                'evidence_root': root + '/guard-active-once',
                'launch_ledger': root + '/launch-once.json',
                'launcher_timeout': 900, 'run_interval': 2,
                'probe_budget': 8, 'heartbeat_timeout': 8, 'term_grace': 3,
                'finish_on_runtime_foreign': True,
            }
        (archive / 'effective-launch-configs.json').write_text(json.dumps(configs, indent=2), encoding='utf-8')
        if str(shared) not in sys.path:
            sys.path.insert(0, str(shared))
        from dry_schema import check
        agent_paths = {h: agents[h]['guard'] for h in HOSTS}
        proof = check(co, HOSTS, agent_paths, configs, archive / 'dry-string-schema')
        (archive / 'dry-call-shape-proof.json').write_text(json.dumps(proof, indent=2), encoding='utf-8')
    except Exception as e:
        error = type(e).__name__ + ': ' + str(e)
        (archive / 'cpu-controller-error.txt').write_text(traceback.format_exc(), encoding='utf-8')

    sampler = (shared / 'sampler_remote.py').read_text(encoding='utf-8')
    post = (perf_assets / 'perf_post_remote.py').read_text(encoding='utf-8')
    sampling = []
    posts = []

    if not error:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)

        def observe(h):
            return m['remote'](h, 'RUN_ROOT=' + repr(root) + '\n' + sampler, 1200)

        sampling = [(h, pool.submit(observe, h)) for h in HOSTS]
        claim.write_text(json.dumps({
            'tag': tag, 'label': label, 'status': 'GUARDED_ADMISSION',
            'archive': str(archive), 'root': root, 'monitor_file': root + '/monitor.json',
            'policy': 'finish_on_runtime_foreign',
        }), encoding='utf-8')
        overall_state['current'] = {
            'label': label, 'phase': 'GUARDED_ADMISSION_AND_RUN',
            'tag': tag, 'root': root, 'utc_epoch': time.time(),
        }
        status_file.write_text(json.dumps(overall_state, indent=2), encoding='utf-8')
        try:
            with co['experiment_lock'](state / 'cann93-deepep-experiment.lock'):
                execution = co['run_attempt'](
                    m['PRE'], HOSTS, {h: agents[h]['guard'] for h in HOSTS},
                    configs, archive / 'execution', timeout=900, stable_seconds=30,
                )
        except BaseException as e:
            error = type(e).__name__ + ': ' + str(e)
            (archive / 'coordinator-error.txt').write_text(traceback.format_exc(), encoding='utf-8')
            execution = {'status': 'COORDINATOR_EXCEPTION', 'error': error}
        finally:
            (archive / 'distributed-execution.json').write_text(json.dumps(execution, indent=2), encoding='utf-8')
            for h in HOSTS:
                try:
                    m['remote'](h, 'import pathlib,json\np=pathlib.Path(' + repr(root + '/sampler.stop') + ');p.write_text("stop");print(json.dumps({"stop_written":True}))', 15)
                except Exception as e:
                    (archive / ('sampler-stop-' + h + '.error')).write_text(type(e).__name__ + ': ' + str(e), encoding='utf-8')
            for h, f in sampling:
                try:
                    (archive / ('sampler-' + h + '.json')).write_text(json.dumps(f.result(timeout=20), indent=2), encoding='utf-8')
                except Exception as e:
                    (archive / ('sampler-' + h + '.error')).write_text(type(e).__name__ + ': ' + str(e), encoding='utf-8')
            pool.shutdown(wait=False)

        def read_post(h):
            code = 'RUN_ROOT=' + repr(root) + '\nBASE_GUARD=' + repr(next(x['result']['guard'] for x in deployment if x['host'] == h)) + '\nNONCE=' + repr(tag) + '\n' + post
            outer = 'import subprocess\np=subprocess.run(["/usr/bin/python3","-S","-c",' + repr(code) + '],capture_output=True,text=True,timeout=55)\nassert p.returncode==0,p.stderr[-900:]\nprint(p.stdout)\n'
            try:
                return {'host': h, 'result': m['remote'](h, outer, 65)}
            except Exception as e:
                return {'host': h, 'error': type(e).__name__ + ': ' + str(e)[-700:]}

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
            posts = list(workers.map(read_post, HOSTS))

    for row in posts:
        h = row['host']
        v = row.get('result', {})
        table = next((x['result']['GIDs'] for x in prepared if x['host'] == h), [])
        mappings = []
        for line in v.get('provider_socket_addresses', []):
            match = re.search(r'family=(\d+) ip=([^\s]+)', line)
            if match:
                family, ip = match.groups()
                hits = [x for x in table if x['IPv6'] == ip]
                mappings.append({'family': int(family), 'IPv6': ip, 'unique_GID1_table_match': family == '10' and len(hits) == 1})
        v['provider_GID1_mapping'] = mappings
    (archive / 'post-result-evidence.json').write_text(json.dumps(posts, indent=2), encoding='utf-8')

    report_ok = False
    dispatch_perf = None
    for row in posts:
        ok, disp = validate_perf_report(row.get('result', {}).get('report'), warmup, num_iters, perf_tail)
        if ok:
            report_ok = True
            dispatch_perf = disp

    cleanup_ok = len(posts) == 2 and all(x.get('result', {}).get('cleanup_confirmed_now') is True for x in posts)
    active_guards = [g for x in posts for g in x.get('result', {}).get('guard_results', []) if g.get('launcher_started') is True]
    guards_ok = len(active_guards) == 2 and all(g.get('exit_code') == 0 and g.get('cleanup_confirmed') is True and g.get('samples_acceptable') is True for g in active_guards)
    runtime_contended = bool(
        (execution and execution.get('runtime_contended') is True)
        or any(g.get('runtime_contended') is True for g in active_guards)
    )
    sample_quality = ('contended' if runtime_contended else 'exclusive') if (guards_ok and report_ok) else 'invalid'
    fd_ok = len(posts) == 2 and all(x.get('result', {}).get('worker_count', 0) >= 16 and x['result']['worker_soft_limits'] == [65536] for x in posts)
    faults = [v for x in posts for v in x.get('result', {}).get('first_errors', [])]
    fd_mismatch = any(any(v != 65536 for v in x.get('result', {}).get('worker_soft_limits', [])) for x in posts)

    passed = bool(
        not error
        and execution
        and execution.get('status') == 'PROCESS_EXECUTION_COMPLETE'
        and report_ok
        and guards_ok
        and cleanup_ok
        and not fd_mismatch
        and not faults
    )
    confirmed_zero_launch = bool(
        not error
        and execution
        and execution.get('status') == 'NOT_LAUNCHED_WAIT'
        and not execution.get('started_hosts')
        and len(active_guards) == 0
        and cleanup_ok
        and all(x.get('result', {}).get('worker_count', 0) == 0 for x in posts)
    )
    status = execution.get('status') if execution else 'NOT_LAUNCHED_CPU_FAILURE'
    result = {
        'label': label,
        'revision': revision,
        'task_status': 'PASS' if passed else 'FAILED',
        'execution_status': status,
        'confirmed_zero_launch': confirmed_zero_launch,
        'reason': execution.get('reason') if execution else None,
        'error': error,
        'correctness_and_perf_verified': report_ok,
        'runtime_contended': runtime_contended,
        'contended_hosts': execution.get('contended_hosts', []) if execution else [],
        'sample_quality': sample_quality,
        'exclusive_samples_acceptable': bool(passed and not runtime_contended),
        'dispatch_perf': dispatch_perf,
        'FD_evidence': 'MISMATCH' if fd_mismatch else 'VERIFIED' if fd_ok else 'UNKNOWN',
        'cleanup_confirmed': cleanup_ok if posts else None,
        'first_errors': faults[:2],
        'root': root,
        'archive': str(archive),
        'hosts': [
            {
                'host': row['host'],
                'worker_count': row.get('result', {}).get('worker_count'),
                'worker_soft_limits': row.get('result', {}).get('worker_soft_limits'),
                'cleanup_confirmed_now': row.get('result', {}).get('cleanup_confirmed_now'),
                'guards': row.get('result', {}).get('guard_results', [])[-2:],
                'provider_GID1_mapping': row.get('result', {}).get('provider_GID1_mapping', []),
                'read_error': row.get('error'),
            }
            for row in posts
        ],
    }
    (archive / 'terminal-summary.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    claim.write_text(json.dumps({
        'status': 'RESULT_CAPTURED', 'label': label, 'tag': tag,
        'archive': str(archive), 'root': root,
        'task_status': result['task_status'], 'sample_quality': sample_quality,
        'runtime_contended': runtime_contended,
        'cleanup_confirmed': result['cleanup_confirmed'],
        'terminal_summary': str(archive / 'terminal-summary.json'),
    }), encoding='utf-8')
    return result


def main():
    args = load_args()
    labels = args.get('labels', ['2609', '807', '2dac'])
    assert isinstance(labels, list) and labels and all(x in ('2609', '807', '2dac') for x in labels)
    wait_idle_seconds = int(args.get('wait_idle_seconds', 2400))
    poll_interval = int(args.get('poll_interval_seconds', 300))
    warmup = int(args.get('warmup', 10))
    num_iters = int(args.get('num_iters', 100))
    perf_tail = int(args.get('perf_tail', 50))

    perf_assets = pathlib.Path(__file__).resolve().parent
    opt_assets = perf_assets.parent / 'opt_native93'
    shared = perf_assets.parent / 'ep32_guard_baseline'

    # Keep shared baseline files verified untouched; bundle admission.py + guard_finish_on_foreign.py
    manifest = json.loads((shared / 'files.sha256.json').read_text(encoding='utf-8'))
    for filename, sha in manifest.items():
        assert hashlib.sha256((shared / filename).read_bytes()).hexdigest() == sha, filename

    guard_policy_bytes = (perf_assets / 'guard_finish_on_foreign.py').read_bytes()
    guard_policy_sha = hashlib.sha256(guard_policy_bytes).hexdigest()
    guard_files = {
        'guard_finish_on_foreign.py': guard_policy_bytes.decode('utf-8'),
        'admission.py': (shared / 'admission.py').read_text(encoding='utf-8'),
    }
    guard_hashes = {
        'guard_finish_on_foreign.py': guard_policy_sha,
        'admission.py': manifest['admission.py'],
    }

    state = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    series = state / 'cann93-deepep-f958288f'
    series_tag = uuid.uuid4().hex[:10]
    series_archive = series / ('ad75-ep32-bs32-perf-' + series_tag)
    series_archive.mkdir()
    status_file = series / 'ad75-ep32-perf-status.json'

    build_marker = json.loads((series / 'cann93-native-opt-three-active.json').read_text(encoding='utf-8'))
    assert build_marker['status'] == 'CPU_BUILD_COMPLETE' and build_marker['root'] == '/root/deepep-build-validation/cann93-native-opt-three-b60180fa95c0'
    results_path = pathlib.Path(build_marker['results'])
    assert results_path.resolve().is_relative_to(pathlib.Path(build_marker['archive']).resolve())
    build_rows = json.loads(results_path.read_text(encoding='utf-8'))

    pins = json.loads((opt_assets / 'pins.json').read_text(encoding='utf-8'))
    wheel_hashes = json.loads((opt_assets / 'wheel_hashes.json').read_text(encoding='utf-8'))
    deployment = json.loads((series / 'monitor-deployment.json').read_text(encoding='utf-8'))
    agents = {x['host']: dict(x['result']) for x in deployment}
    m = runpy.run_path(str(state / 'productfa10-performance-driver.py'))
    co = runpy.run_path(str(perf_assets / 'coordinator_finish_on_foreign.py'))

    def probe_host(h):
        try:
            code = 'BASE_GUARD=' + repr(agents[h]['guard']) + '\n' + OCCUPANCY_PROBE_CODE
            outer = 'import subprocess\np=subprocess.run([' + repr(agents[h]['agent_python']) + ',"-S","-c",' + repr(code) + '],capture_output=True,text=True,timeout=35)\nassert p.returncode==0,p.stderr[-500:]\nprint(p.stdout)\n'
            return {'host': h, 'result': m['remote'](h, outer, 45)}
        except Exception as e:
            return {'host': h, 'error': type(e).__name__ + ': ' + str(e)[-250:]}

    def probe_pair():
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(probe_host, HOSTS))

    overall = {
        'series_tag': series_tag,
        'policy': 'finish_on_runtime_foreign_mark_contended',
        'poll_interval_seconds': poll_interval,
        'archive': str(series_archive),
        'labels': labels,
        'started_utc': time.time(),
        'status': 'WAITING_IDLE',
        'polls': 0,
        'prelaunch_retries': 0,
        'last_occupancy': None,
        'current': None,
        'results': {},
        'comparisons': {},
    }
    status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')

    wait_deadline = time.monotonic() + wait_idle_seconds
    stopped_reason = None

    for label in labels:
        while True:
            # Read-only idle poll (every poll_interval=300s) before attempting admission
            idle = False
            while True:
                overall['polls'] += 1
                began = time.monotonic()
                rows = probe_pair()
                if any(r.get('error') for r in rows):
                    overall['last_occupancy'] = rows
                    overall['status'] = 'PROBE_ERROR'
                    status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')
                    stopped_reason = 'READ_ONLY_PROBE_FAILED'
                    break
                if any(r['result'].get('live_experiment_procs') for r in rows):
                    overall['last_occupancy'] = rows
                    overall['status'] = 'LIVE_OWNED_RESIDUAL_BLOCKED'
                    status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')
                    stopped_reason = 'LIVE_EXPERIMENT_PROCS_PRESENT'
                    break
                idle = all(
                    r['result']['occupancy'].get('available') is True
                    and r['result']['occupancy'].get('occupied_pid_count') == 0
                    and r['result']['occupancy'].get('unknown_pid_count') == 0
                    for r in rows
                )
                overall['last_occupancy'] = [
                    {'host': r['host'], 'utc_epoch': time.time(), **r['result']['occupancy']}
                    for r in rows
                ]
                overall['status'] = 'IDLE_READY_' + label if idle else 'WAITING_IDLE_FOR_' + label
                status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')
                if idle or time.monotonic() >= wait_deadline:
                    break
                target = min(wait_deadline, began + poll_interval)
                while time.monotonic() < target:
                    time.sleep(min(20, target - time.monotonic()))

            if stopped_reason:
                break
            if not idle:
                stopped_reason = 'IDLE_WAIT_TIMEOUT'
                overall['status'] = 'NOT_LAUNCHED_BUSY_TIMEOUT'
                status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')
                break

            res = _run_one_attempt(
                label, series, state, m, deployment, co,
                shared, opt_assets, perf_assets, guard_files, guard_hashes, guard_policy_sha,
                build_rows, pins, wheel_hashes, warmup, num_iters, perf_tail,
                status_file, overall,
            )
            overall['current'] = None

            # If pre-launch admission lost its window with PROVEN zero device launch,
            # wait poll_interval (300s) and retry within wait_deadline instead of exiting on single busy.
            if res['confirmed_zero_launch'] and time.monotonic() < wait_deadline:
                overall['prelaunch_retries'] += 1
                overall['status'] = 'PRELAUNCH_BUSY_WAITING_RETRY_' + label
                overall.setdefault('prelaunch_wait_history', []).append({
                    'label': label, 'utc_epoch': time.time(),
                    'reason': res.get('reason'), 'archive': res.get('archive'),
                })
                status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')
                target = min(wait_deadline, time.monotonic() + poll_interval)
                while time.monotonic() < target:
                    time.sleep(min(20, target - time.monotonic()))
                continue

            overall['results'][label] = res
            status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')

            if res['cleanup_confirmed'] is not True:
                stopped_reason = 'CLEANUP_UNCONFIRMED_AFTER_' + label
            elif res['task_status'] != 'PASS':
                if label == '2609' or str(res.get('execution_status', '')).startswith('NOT_LAUNCHED'):
                    stopped_reason = 'STOPPED_AFTER_' + label + '_' + str(res.get('reason') or res.get('execution_status'))
            break

        if stopped_reason:
            break

    ctrl_res = overall['results'].get('2609') or {}
    ctrl_perf = ctrl_res.get('dispatch_perf')
    ctrl_qual = ctrl_res.get('sample_quality', 'invalid')
    for cand_label in ('807', '2dac'):
        cand_res = overall['results'].get(cand_label) or {}
        cand_perf = cand_res.get('dispatch_perf')
        cand_qual = cand_res.get('sample_quality', 'invalid')
        if cand_perf and ctrl_perf:
            overall['comparisons'][cand_label + '_vs_2609'] = compute_delta(
                cand_perf, ctrl_perf, cand_qual, ctrl_qual)

    all_passed = (
        not stopped_reason
        and len(overall['results']) == len(labels)
        and all(overall['results'][lbl]['task_status'] == 'PASS' for lbl in labels)
    )
    overall['finished_utc'] = time.time()
    overall['stopped_reason'] = stopped_reason
    overall['status'] = 'ALL_PASS' if all_passed else (stopped_reason or 'PARTIAL_OR_FAILED')
    (series_archive / 'series-summary.json').write_text(json.dumps(overall, indent=2), encoding='utf-8')
    status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')
    print(json.dumps(overall, ensure_ascii=False))
    if not all_passed:
        raise SystemExit(1)


if __name__ == '__main__':
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        print(json.dumps({
            'status': 'CONTROLLER_ERROR',
            'error': type(exc).__name__ + ': ' + str(exc)[-700:],
        }, ensure_ascii=False))
        raise SystemExit(1)
