"""Same-round paired EP32 BS32 correctness + performance runner: O1 (807) vs O1+O5."""
import pathlib, json, runpy, uuid, hashlib, concurrent.futures, traceback, time, sys, re

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import run_candidate_perf as rcp

HOSTS = rcp.HOSTS
BASE_SHA = rcp.BASE_SHA
XML_HASHES = rcp.XML_HASHES
O1_LABEL = '807'
O1_REVISION = '807f9349393606511390db7a35f004517ab34116'
DEFAULT_LAUNCHER_SHA = '9e526dc5e2ae84e46520bfb45ba880e83ba8359cde8a86c54273beaa7143e482'


def validate_paired_args(args):
    marker = args.get('candidate_build_marker', '')
    assert isinstance(marker, str) and marker and '/' not in marker and '\\' not in marker and '..' not in marker, 'candidate_build_marker must be a filename under series'
    rev = args.get('candidate_revision', '')
    assert isinstance(rev, str) and re.fullmatch(r'[0-9a-f]{40}', rev), 'candidate_revision must be a 40-char lowercase hex SHA'
    label = args.get('candidate_label', 'o1o5')
    assert isinstance(label, str) and re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,31}', label) and label != O1_LABEL, 'invalid candidate_label'
    order = args.get('order', [O1_LABEL, label])
    assert isinstance(order, list) and len(order) >= 2 and all(x in (O1_LABEL, label) for x in order), 'order must contain 807 and candidate_label'
    assert O1_LABEL in order and label in order, 'order must include both 807 and candidate_label'
    wheel_hashes = args.get('candidate_wheel_hashes')
    if wheel_hashes is not None:
        assert isinstance(wheel_hashes, dict) and set(wheel_hashes) == set(HOSTS)
        for h in HOSTS:
            assert isinstance(wheel_hashes[h], str) and re.fullmatch(r'[0-9a-f]{64}', wheel_hashes[h])
    launcher_sha = args.get('expected_launcher_sha256', DEFAULT_LAUNCHER_SHA)
    assert isinstance(launcher_sha, str) and re.fullmatch(r'[0-9a-f]{64}', launcher_sha)
    return {
        'candidate_build_marker': marker,
        'candidate_revision': rev,
        'candidate_label': label,
        'candidate_wheel_hashes': wheel_hashes,
        'expected_launcher_sha256': launcher_sha,
        'order': order,
        'wait_idle_seconds': int(args.get('wait_idle_seconds', 2400)),
        'poll_interval_seconds': int(args.get('poll_interval_seconds', 300)),
        'warmup': int(args.get('warmup', 10)),
        'num_iters': int(args.get('num_iters', 100)),
        'perf_tail': int(args.get('perf_tail', 50)),
    }


def _load_target_specs(series, opt_assets, cfg):
    # 1. Control O1 (807): reuse verified build from cann93-native-opt-three-b60180fa95c0
    o1_marker = json.loads((series / 'cann93-native-opt-three-active.json').read_text(encoding='utf-8'))
    assert o1_marker['status'] == 'CPU_BUILD_COMPLETE' and o1_marker['root'] == '/root/deepep-build-validation/cann93-native-opt-three-b60180fa95c0'
    o1_results_path = pathlib.Path(o1_marker['results'])
    assert o1_results_path.resolve().is_relative_to(pathlib.Path(o1_marker['archive']).resolve())
    o1_rows = json.loads(o1_results_path.read_text(encoding='utf-8'))
    o1_wheels = json.loads((opt_assets / 'wheel_hashes.json').read_text(encoding='utf-8'))[O1_LABEL]
    o1_receipts = {}
    for row in o1_rows:
        assert row['result']['status'] == 'ALL_THREE_FRESH_CANN93_CPU_PASS' and row['result']['protected_state_unchanged'] is True
        found = [v for v in row['result']['candidates'] if v['label'] == O1_LABEL]
        assert len(found) == 1 and found[0]['revision'] == O1_REVISION and found[0]['wheel_sha256'] == o1_wheels[row['host']]
        o1_receipts[row['host']] = found[0]
    o1_sdk_libs = o1_receipts[HOSTS[0]]['CPU']['bundled_libraries']
    assert o1_sdk_libs == o1_receipts[HOSTS[1]]['CPU']['bundled_libraries']

    # 2. Candidate O1+O5: load freshly built isolated artifact from candidate_build_marker
    cand_marker_path = series / cfg['candidate_build_marker']
    assert cand_marker_path.resolve().is_relative_to(series.resolve())
    cand_marker = json.loads(cand_marker_path.read_text(encoding='utf-8'))
    assert cand_marker['status'] == 'CPU_BUILD_COMPLETE'
    assert cand_marker['label'] == cfg['candidate_label']
    assert cand_marker['revision'] == cfg['candidate_revision']
    cand_results_path = pathlib.Path(cand_marker['results'])
    assert cand_results_path.resolve().is_relative_to(pathlib.Path(cand_marker['archive']).resolve())
    cand_rows = json.loads(cand_results_path.read_text(encoding='utf-8'))
    cand_receipts = {}
    cand_wheels = {}
    for row in cand_rows:
        assert row['result']['status'] == 'SINGLE_CANDIDATE_FRESH_CANN93_CPU_PASS' and row['result']['protected_state_unchanged'] is True
        found = [v for v in row['result']['candidates'] if v['label'] == cfg['candidate_label']]
        assert len(found) == 1 and found[0]['revision'] == cfg['candidate_revision']
        cand_receipts[row['host']] = found[0]
        cand_wheels[row['host']] = found[0]['wheel_sha256']
        if cfg['candidate_wheel_hashes'] is not None:
            assert cand_wheels[row['host']] == cfg['candidate_wheel_hashes'][row['host']]
    # Verify exact same 4 CANN 9.3.0 SHMEM SDK libraries across both candidates and both hosts
    assert cand_receipts[HOSTS[0]]['CPU']['bundled_libraries'] == o1_sdk_libs
    assert cand_receipts[HOSTS[1]]['CPU']['bundled_libraries'] == o1_sdk_libs

    return {
        O1_LABEL: {
            'label': O1_LABEL,
            'revision': O1_REVISION,
            'build_root_base': o1_marker['root'],
            'receipts': o1_receipts,
            'wheel_hashes': o1_wheels,
            'launcher_sha': DEFAULT_LAUNCHER_SHA,
            'reused_build_artifact': True,
        },
        cfg['candidate_label']: {
            'label': cfg['candidate_label'],
            'revision': cfg['candidate_revision'],
            'build_root_base': cand_marker['root'],
            'receipts': cand_receipts,
            'wheel_hashes': cand_wheels,
            'launcher_sha': cfg['expected_launcher_sha256'],
            'reused_build_artifact': False,
        },
    }


def _run_one_spec_attempt(
    spec, run_key, series, state, m, deployment, co,
    shared, opt_assets, perf_assets, guard_files, guard_hashes, guard_policy_sha,
    warmup, num_iters, perf_tail, status_file, overall_state,
):
    label = spec['label']
    revision = spec['revision']
    receipts = spec['receipts']
    expected_wheels = spec['wheel_hashes']

    tag = uuid.uuid4().hex[:12]
    name = 'native-opt93-' + label + '-paired-' + tag
    archive = series / name
    archive.mkdir()
    root = '/root/deepep-test-validation/' + name
    claim = series / ('native-opt93-' + label + '-paired-' + tag + '.json')
    with claim.open('x', encoding='utf-8') as f:
        json.dump({
            'status': 'CPU_PREPARING', 'run_key': run_key, 'label': label,
            'revision': revision, 'tag': tag, 'archive': str(archive),
            'root': root, 'device_launch': False, 'policy': 'finish_on_runtime_foreign',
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
            'BUILD_ROOT_BASE': spec['build_root_base'],
            'LAUNCHER_SHA': spec['launcher_sha'],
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
            'tag': tag, 'run_key': run_key, 'label': label, 'revision': revision,
            'status': 'GUARDED_ADMISSION', 'archive': str(archive), 'root': root,
            'monitor_file': root + '/monitor.json', 'policy': 'finish_on_runtime_foreign',
        }), encoding='utf-8')
        overall_state['current'] = {
            'run_key': run_key, 'label': label, 'revision': revision,
            'phase': 'GUARDED_ADMISSION_AND_RUN', 'tag': tag, 'root': root, 'utc_epoch': time.time(),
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
        ok, disp = rcp.validate_perf_report(row.get('result', {}).get('report'), warmup, num_iters, perf_tail)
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
        'run_key': run_key,
        'label': label,
        'revision': revision,
        'reused_build_artifact': spec['reused_build_artifact'],
        'fresh_jit_cache_per_run': True,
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
        'status': 'RESULT_CAPTURED', 'run_key': run_key, 'label': label,
        'revision': revision, 'tag': tag, 'archive': str(archive), 'root': root,
        'task_status': result['task_status'], 'sample_quality': sample_quality,
        'runtime_contended': runtime_contended,
        'cleanup_confirmed': result['cleanup_confirmed'],
        'terminal_summary': str(archive / 'terminal-summary.json'),
    }), encoding='utf-8')
    return result


def main():
    cfg = validate_paired_args(rcp.load_args())
    perf_assets = pathlib.Path(__file__).resolve().parent
    opt_assets = perf_assets.parent / 'opt_native93'
    shared = perf_assets.parent / 'ep32_guard_baseline'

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
    specs = _load_target_specs(series, opt_assets, cfg)

    series_tag = uuid.uuid4().hex[:10]
    series_archive = series / ('ad75-o1-vs-' + cfg['candidate_label'] + '-' + series_tag)
    series_archive.mkdir()
    status_file = series / 'ad75-o1-vs-o1o5-perf-status.json'

    deployment = json.loads((series / 'monitor-deployment.json').read_text(encoding='utf-8'))
    agents = {x['host']: dict(x['result']) for x in deployment}
    m = runpy.run_path(str(state / 'productfa10-performance-driver.py'))
    co = runpy.run_path(str(perf_assets / 'coordinator_finish_on_foreign.py'))

    def probe_host(h):
        try:
            code = 'BASE_GUARD=' + repr(agents[h]['guard']) + '\n' + rcp.OCCUPANCY_PROBE_CODE
            outer = 'import subprocess\np=subprocess.run([' + repr(agents[h]['agent_python']) + ',"-S","-c",' + repr(code) + '],capture_output=True,text=True,timeout=35)\nassert p.returncode==0,p.stderr[-500:]\nprint(p.stdout)\n'
            return {'host': h, 'result': m['remote'](h, outer, 45)}
        except Exception as e:
            return {'host': h, 'error': type(e).__name__ + ': ' + str(e)[-250:]}

    def probe_pair():
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(probe_host, HOSTS))

    overall = {
        'series_tag': series_tag,
        'experiment': 'same_round_O1_vs_' + cfg['candidate_label'],
        'policy': 'finish_on_runtime_foreign_mark_contended',
        'poll_interval_seconds': cfg['poll_interval_seconds'],
        'archive': str(series_archive),
        'order': cfg['order'],
        'control': {'label': O1_LABEL, 'revision': O1_REVISION},
        'candidate': {'label': cfg['candidate_label'], 'revision': cfg['candidate_revision'], 'build_marker': cfg['candidate_build_marker']},
        'started_utc': time.time(),
        'status': 'WAITING_IDLE',
        'polls': 0,
        'prelaunch_retries': 0,
        'last_occupancy': None,
        'current': None,
        'runs': [],
        'latest_by_label': {},
        'comparisons': {},
    }
    status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')

    wait_deadline = time.monotonic() + cfg['wait_idle_seconds']
    stopped_reason = None

    for idx, label in enumerate(cfg['order'], 1):
        run_key = str(idx) + '_' + label
        while True:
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
                overall['status'] = 'IDLE_READY_' + run_key if idle else 'WAITING_IDLE_FOR_' + run_key
                status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')
                if idle or time.monotonic() >= wait_deadline:
                    break
                target = min(wait_deadline, began + cfg['poll_interval_seconds'])
                while time.monotonic() < target:
                    time.sleep(min(20, target - time.monotonic()))

            if stopped_reason:
                break
            if not idle:
                stopped_reason = 'IDLE_WAIT_TIMEOUT'
                overall['status'] = 'NOT_LAUNCHED_BUSY_TIMEOUT'
                status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')
                break

            res = _run_one_spec_attempt(
                specs[label], run_key, series, state, m, deployment, co,
                shared, opt_assets, perf_assets, guard_files, guard_hashes, guard_policy_sha,
                cfg['warmup'], cfg['num_iters'], cfg['perf_tail'], status_file, overall,
            )
            overall['current'] = None

            if res['confirmed_zero_launch'] and time.monotonic() < wait_deadline:
                overall['prelaunch_retries'] += 1
                overall['status'] = 'PRELAUNCH_BUSY_WAITING_RETRY_' + run_key
                overall.setdefault('prelaunch_wait_history', []).append({
                    'run_key': run_key, 'utc_epoch': time.time(),
                    'reason': res.get('reason'), 'archive': res.get('archive'),
                })
                status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')
                target = min(wait_deadline, time.monotonic() + cfg['poll_interval_seconds'])
                while time.monotonic() < target:
                    time.sleep(min(20, target - time.monotonic()))
                continue

            overall['runs'].append(res)
            overall['latest_by_label'][label] = res
            status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')

            if res['cleanup_confirmed'] is not True:
                stopped_reason = 'CLEANUP_UNCONFIRMED_AFTER_' + run_key
            elif res['task_status'] != 'PASS':
                stopped_reason = 'STOPPED_AFTER_' + run_key + '_' + str(res.get('reason') or res.get('execution_status'))
            break

        if stopped_reason:
            break

    ctrl_res = overall['latest_by_label'].get(O1_LABEL) or {}
    cand_res = overall['latest_by_label'].get(cfg['candidate_label']) or {}
    if ctrl_res.get('dispatch_perf') and cand_res.get('dispatch_perf'):
        overall['comparisons'][cfg['candidate_label'] + '_vs_807'] = rcp.compute_delta(
            cand_res['dispatch_perf'], ctrl_res['dispatch_perf'],
            cand_res.get('sample_quality', 'invalid'), ctrl_res.get('sample_quality', 'invalid'),
        )

    all_passed = (
        not stopped_reason
        and len(overall['runs']) == len(cfg['order'])
        and all(r['task_status'] == 'PASS' for r in overall['runs'])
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
