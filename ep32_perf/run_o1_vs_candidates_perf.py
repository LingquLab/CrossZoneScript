"""Same-round multi-candidate & multi-shape (B=M=32/64/128) EP32 correctness+perf runner vs O1 (807)."""
import pathlib, json, runpy, uuid, hashlib, concurrent.futures, traceback, time, sys, re

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import run_candidate_perf as rcp

HOSTS = rcp.HOSTS
BASE_SHA = rcp.BASE_SHA
XML_HASHES = rcp.XML_HASHES
O1_LABEL = '807'
O1_REVISION = '807f9349393606511390db7a35f004517ab34116'
DEFAULT_LAUNCHER_SHA = '9e526dc5e2ae84e46520bfb45ba880e83ba8359cde8a86c54273beaa7143e482'
ALLOWED_SHAPES = (32, 64, 128)


def validate_matrix_args(args):
    candidates = args.get('candidates')
    assert isinstance(candidates, dict) and 1 <= len(candidates) <= 8, 'candidates must be a dict of label -> spec'
    norm_cands = {}
    for label, spec in candidates.items():
        assert isinstance(label, str) and re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,31}', label) and label != O1_LABEL
        assert isinstance(spec, dict)
        marker = spec.get('build_marker', '')
        assert isinstance(marker, str) and marker and '/' not in marker and '\\' not in marker and '..' not in marker
        rev = spec.get('revision', '')
        assert isinstance(rev, str) and re.fullmatch(r'[0-9a-f]{40}', rev)
        wh = spec.get('wheel_hashes')
        if wh is not None:
            assert isinstance(wh, dict) and set(wh) == set(HOSTS)
            for h in HOSTS:
                assert isinstance(wh[h], str) and re.fullmatch(r'[0-9a-f]{64}', wh[h])
        lsha = spec.get('expected_launcher_sha256', DEFAULT_LAUNCHER_SHA)
        assert isinstance(lsha, str) and re.fullmatch(r'[0-9a-f]{64}', lsha)
        norm_cands[label] = {
            'build_marker': marker,
            'revision': rev,
            'wheel_hashes': wh,
            'expected_launcher_sha256': lsha,
        }

    plan = args.get('plan')
    assert isinstance(plan, list) and len(plan) >= 2, 'plan must be a list of {label, num_tokens}'
    norm_plan = []
    valid_labels = set(norm_cands) | {O1_LABEL}
    shapes_with_o1 = set()
    shapes_with_cand = set()
    for step in plan:
        assert isinstance(step, dict)
        lbl = step.get('label')
        b = int(step.get('num_tokens', 32))
        assert lbl in valid_labels, 'unknown label in plan: ' + str(lbl)
        assert b in ALLOWED_SHAPES, 'num_tokens must be in (32, 64, 128), got: ' + str(b)
        norm_plan.append({'label': lbl, 'num_tokens': b})
        if lbl == O1_LABEL:
            shapes_with_o1.add(b)
        else:
            shapes_with_cand.add(b)
    # Every candidate shape must have a same-shape O1 (807) control in the same round!
    assert shapes_with_cand.issubset(shapes_with_o1), 'every tested shape must include same-shape 807 control'

    return {
        'candidates': norm_cands,
        'plan': norm_plan,
        'wait_idle_seconds': int(args.get('wait_idle_seconds', 2400)),
        'poll_interval_seconds': int(args.get('poll_interval_seconds', 300)),
        'warmup': int(args.get('warmup', 10)),
        'num_iters': int(args.get('num_iters', 100)),
        'perf_tail': int(args.get('perf_tail', 50)),
        'status_file_name': str(args.get('status_file_name', 'ad75-o1-vs-candidates-perf-status.json')),
    }


def _load_specs(series, opt_assets, cfg):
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

    specs = {
        O1_LABEL: {
            'label': O1_LABEL,
            'revision': O1_REVISION,
            'build_root_base': o1_marker['root'],
            'receipts': o1_receipts,
            'wheel_hashes': o1_wheels,
            'launcher_sha': DEFAULT_LAUNCHER_SHA,
            'reused_build_artifact': True,
        }
    }
    for label, cspec in cfg['candidates'].items():
        mp = series / cspec['build_marker']
        assert mp.resolve().is_relative_to(series.resolve())
        mdata = json.loads(mp.read_text(encoding='utf-8'))
        assert mdata['status'] == 'CPU_BUILD_COMPLETE'
        assert mdata['label'] == label and mdata['revision'] == cspec['revision']
        rpath = pathlib.Path(mdata['results'])
        assert rpath.resolve().is_relative_to(pathlib.Path(mdata['archive']).resolve())
        rows = json.loads(rpath.read_text(encoding='utf-8'))
        receipts = {}
        wheels = {}
        for row in rows:
            assert row['result']['status'] == 'SINGLE_CANDIDATE_FRESH_CANN93_CPU_PASS' and row['result']['protected_state_unchanged'] is True
            found = [v for v in row['result']['candidates'] if v['label'] == label]
            assert len(found) == 1 and found[0]['revision'] == cspec['revision']
            receipts[row['host']] = found[0]
            wheels[row['host']] = found[0]['wheel_sha256']
            if cspec['wheel_hashes'] is not None:
                assert wheels[row['host']] == cspec['wheel_hashes'][row['host']]
        assert receipts[HOSTS[0]]['CPU']['bundled_libraries'] == o1_sdk_libs
        assert receipts[HOSTS[1]]['CPU']['bundled_libraries'] == o1_sdk_libs
        specs[label] = {
            'label': label,
            'revision': cspec['revision'],
            'build_root_base': mdata['root'],
            'receipts': receipts,
            'wheel_hashes': wheels,
            'launcher_sha': cspec['expected_launcher_sha256'],
            'reused_build_artifact': False,
        }
    return specs


def _run_one_step(
    spec, num_tokens, run_key, series, state, m, deployment, co,
    shared, opt_assets, perf_assets, guard_files, guard_hashes, guard_policy_sha,
    warmup, num_iters, perf_tail, status_file, overall_state,
):
    label = spec['label']
    revision = spec['revision']
    receipts = spec['receipts']
    expected_wheels = spec['wheel_hashes']

    tag = uuid.uuid4().hex[:12]
    name = 'native-opt93-' + label + '-b' + str(num_tokens) + '-' + tag
    archive = series / name
    archive.mkdir()
    root = '/root/deepep-test-validation/' + name
    claim = series / (name + '.json')
    with claim.open('x', encoding='utf-8') as f:
        json.dump({
            'status': 'CPU_PREPARING', 'run_key': run_key, 'label': label,
            'num_tokens': num_tokens, 'revision': revision, 'tag': tag,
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
            'BUILD_ROOT_BASE': spec['build_root_base'],
            'LAUNCHER_SHA': spec['launcher_sha'],
            'NUM_TOKENS': num_tokens,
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
            'tag': tag, 'run_key': run_key, 'label': label, 'num_tokens': num_tokens,
            'revision': revision, 'status': 'GUARDED_ADMISSION',
            'archive': str(archive), 'root': root, 'monitor_file': root + '/monitor.json',
            'policy': 'finish_on_runtime_foreign',
        }), encoding='utf-8')
        overall_state['current'] = {
            'run_key': run_key, 'label': label, 'num_tokens': num_tokens,
            'revision': revision, 'phase': 'GUARDED_ADMISSION_AND_RUN',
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
    observed_route_sha = None
    for row in posts:
        rep = row.get('result', {}).get('report')
        ok, disp = rcp.validate_perf_report(rep, warmup, num_iters, perf_tail, expected_num_tokens=num_tokens)
        if ok:
            report_ok = True
            dispatch_perf = disp
            observed_route_sha = (rep.get('results') or [{}])[0].get('route_sha256')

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
        'num_tokens': num_tokens,
        'revision': revision,
        'route_sha256': observed_route_sha,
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
        'num_tokens': num_tokens, 'revision': revision, 'tag': tag,
        'archive': str(archive), 'root': root, 'task_status': result['task_status'],
        'sample_quality': sample_quality, 'runtime_contended': runtime_contended,
        'cleanup_confirmed': result['cleanup_confirmed'],
        'terminal_summary': str(archive / 'terminal-summary.json'),
    }), encoding='utf-8')
    return result


def compute_same_shape_comparisons(latest_by_key):
    """Compare every (label, B) against same-shape (807, B) with route_sha256 parity check."""
    out = {}
    for key, cand in latest_by_key.items():
        lbl = cand.get('label')
        b = cand.get('num_tokens')
        if lbl == O1_LABEL or not cand.get('dispatch_perf'):
            continue
        ctrl_key = O1_LABEL + '@B' + str(b)
        ctrl = latest_by_key.get(ctrl_key)
        if not ctrl or not ctrl.get('dispatch_perf'):
            continue
        delta = rcp.compute_delta(
            cand['dispatch_perf'], ctrl['dispatch_perf'],
            cand.get('sample_quality', 'invalid'), ctrl.get('sample_quality', 'invalid'),
        )
        route_match = bool(cand.get('route_sha256') and cand.get('route_sha256') == ctrl.get('route_sha256'))
        delta['num_tokens'] = b
        delta['route_sha256_match'] = route_match
        delta['candidate_route_sha256'] = cand.get('route_sha256')
        delta['control_route_sha256'] = ctrl.get('route_sha256')
        if not route_match:
            delta['comparable_exclusive'] = False
            delta['warning'] = 'ROUTE_SHA256_MISMATCH'
        out[lbl + '_vs_807@B' + str(b)] = delta
    return out


def main():
    cfg = validate_matrix_args(rcp.load_args())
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
    specs = _load_specs(series, opt_assets, cfg)

    series_tag = uuid.uuid4().hex[:10]
    series_archive = series / ('ad75-o1-vs-cands-' + series_tag)
    series_archive.mkdir()
    assert '/' not in cfg['status_file_name'] and '\\' not in cfg['status_file_name'] and '..' not in cfg['status_file_name']
    status_file = series / cfg['status_file_name']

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
        'experiment': 'same_round_O1_vs_candidates_multi_shape',
        'policy': 'finish_on_runtime_foreign_mark_contended',
        'poll_interval_seconds': cfg['poll_interval_seconds'],
        'archive': str(series_archive),
        'plan': cfg['plan'],
        'control': {'label': O1_LABEL, 'revision': O1_REVISION},
        'candidates': {k: {'revision': v['revision'], 'build_marker': v['build_marker']} for k, v in cfg['candidates'].items()},
        'started_utc': time.time(),
        'status': 'WAITING_IDLE',
        'polls': 0,
        'prelaunch_retries': 0,
        'last_occupancy': None,
        'current': None,
        'runs': [],
        'latest_by_key': {},
        'comparisons': {},
    }
    status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')

    wait_deadline = time.monotonic() + cfg['wait_idle_seconds']
    stopped_reason = None

    for idx, step in enumerate(cfg['plan'], 1):
        label = step['label']
        num_tokens = step['num_tokens']
        key = label + '@B' + str(num_tokens)
        run_key = str(idx) + '_' + label + '_B' + str(num_tokens)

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

            res = _run_one_step(
                specs[label], num_tokens, run_key, series, state, m, deployment, co,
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
            overall['latest_by_key'][key] = res
            status_file.write_text(json.dumps(overall, indent=2), encoding='utf-8')

            if res['cleanup_confirmed'] is not True:
                stopped_reason = 'CLEANUP_UNCONFIRMED_AFTER_' + run_key
            elif res['task_status'] != 'PASS' and label == O1_LABEL:
                stopped_reason = 'CONTROL_807_FAILED_' + run_key + '_' + str(res.get('reason') or res.get('execution_status'))
            break

        if stopped_reason:
            break

    overall['comparisons'] = compute_same_shape_comparisons(overall['latest_by_key'])
    all_passed = (
        not stopped_reason
        and len(overall['runs']) == len(cfg['plan'])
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
