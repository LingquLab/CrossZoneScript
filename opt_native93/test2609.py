def _execute():
    import pathlib, json, runpy, uuid, hashlib, inspect, concurrent.futures, traceback, time
    assets = pathlib.Path(__file__).resolve().parent
    shared=assets.parent/'ep32_guard_baseline'
    state = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    series = state / 'cann93-deepep-f958288f'
    buildroot = '/root/deepep-build-validation/cann93-native-opt-three-b60180fa95c0/2609'
    hosts = ['90.90.93.83', '90.90.93.86']
    tag = uuid.uuid4().hex[:12]
    name = 'native-opt93-2609-correctness-' + tag
    archive = series / name
    archive.mkdir()
    root = '/root/deepep-test-validation/' + name
    claim = series / 'native-opt93-2609-correctness-once.json'
    with claim.open('x') as f:
        json.dump({'status': 'CPU_PREPARING', 'tag': tag, 'archive': str(archive), 'root': root, 'device_launch': False}, f)
    build_marker=json.loads((series/'cann93-native-opt-three-active.json').read_text())
    assert build_marker['status']=='CPU_BUILD_COMPLETE' and build_marker['root']=='/root/deepep-build-validation/cann93-native-opt-three-b60180fa95c0'
    results_path=pathlib.Path(build_marker['results']);assert results_path.resolve().is_relative_to(pathlib.Path(build_marker['archive']).resolve())
    rows=json.loads(results_path.read_text())
    receipts={}
    for row in rows:
        assert row['result']['status']=='ALL_THREE_FRESH_CANN93_CPU_PASS' and row['result']['protected_state_unchanged'] is True
        found=[v for v in row['result']['candidates'] if v['label']=='2609']
        assert len(found)==1 and found[0]['revision']=='2609f150a05239855738bdce48bc07e73ba44c64'
        receipts[row['host']]=found[0]
    assert receipts[hosts[0]]['CPU']['bundled_libraries']==receipts[hosts[1]]['CPU']['bundled_libraries']
    expected_wheels={'90.90.93.83':'472f0ace8d5549b655e25f2007e9010d5ce59c96fca458d9454180c76feb08af','90.90.93.86':'c3b7e6723cd0f8dfcd219471ea91b9751a6bc65b5597e3d64888f1cec03e92fe'}
    xml_hashes = {'90.90.93.83': '9e787f4ea57f96872ff9167f4fc73ca121f0a9a8a4037d291c894c8167768392', '90.90.93.86': '153493334822990d6b831c306d08b57d38fca8a35dcdd9f2b340dadc5ef94e89'}
    deployment = json.loads((series / 'monitor-deployment.json').read_text())
    agents = {x['host']: dict(x['result']) for x in deployment}
    m = runpy.run_path(str(state / 'productfa10-performance-driver.py'))
    co_path = shared/'coordinator_recovery.py'
    manifest=json.loads((shared/'files.sha256.json').read_text())
    assert hashlib.sha256(co_path.read_bytes()).hexdigest()==manifest[co_path.name]
    co=runpy.run_path(str(co_path))
    assert list(inspect.signature(co['wait_then_run']).parameters)==['pre','hosts','agent_paths','configs','archive','lock_path','wait_seconds','verify_not_launched']
    with co['experiment_lock'](state / 'cann93-deepep-experiment.lock'):
        pass
    BASE_SHA='31d90d6d40fa5d4fc886153bb7749eef62c0cc4c0065adfa65d84e0d5de7b4a4'
    CANDIDATE_SHA='8173cfeaa5edc2e141c97f9b8eb48a439b9e71bd143c401eaef5487e00bb0481'
    manifest=json.loads((shared/'files.sha256.json').read_text())
    for filename,sha in manifest.items():assert hashlib.sha256((shared/filename).read_bytes()).hexdigest()==sha,filename
    names=('guard.py','guard_before.py','test_guard.py','test_identity_race.py','test_admission.py','admission.py')
    guard_files={n:(shared/n).read_text(encoding='utf-8') for n in names}
    guard_hashes={n:manifest[n] for n in names}
    assert guard_hashes['guard.py']==CANDIDATE_SHA and guard_hashes['guard_before.py']==BASE_SHA
    cpu_script = (assets / 'test_cpu_identity.py').read_text(encoding='utf-8')
    guard_entry = (shared / 'guard_entry_template.py').read_text(encoding='utf-8')
    prepare = (assets / 'test_prepare_remote.py').read_text(encoding='utf-8')

    def prepare_host(h):
        v = receipts[h]
        assert v['status'] == 'FRESH_CANN93_NATIVE_RUNTIME_CPU_PASS' and v['wheel_sha256'] == expected_wheels[h]
        vals = {'RUN_ROOT': root, 'EXPECTED': v, 'WHEEL_SHA': expected_wheels[h], 'XML_HASH': xml_hashes[h], 'BASE_GUARD': agents[h]['guard'], 'CPU_SCRIPT': cpu_script, 'GUARD_ENTRY': guard_entry, 'NODE_RANK': hosts.index(h), 'NONCE': tag, 'BASE_SHA': BASE_SHA, 'CANDIDATE_SHA': CANDIDATE_SHA, 'AGENT_PYTHON': agents[h]['agent_python'], 'GUARD_FILES': guard_files, 'GUARD_HASHES': guard_hashes}
        code = ''.join((k + '=' + repr(value) + '\n' for k, value in vals.items())) + prepare
        return {'host': h, 'result': m['remote'](h, code, 200)}
    prepared = []
    configs = {}
    error = None
    execution = None
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            prepared = list(pool.map(prepare_host, hosts))
        (archive / 'cpu-preflight.json').write_text(json.dumps(prepared, indent=2))
        for row in prepared:
            h = row['host']
            v = row['result']
            agents[h]['guard'] = v['guard']
            agents[h]['sha256'] = v['guard_sha256']
            configs[h] = {'argv': ['/bin/bash', '--noprofile', '--norc', v['launcher']], 'cwd': root, 'environment': {}, 'nonce': tag, 'agent_python': agents[h]['agent_python'], 'evidence_root': root + '/guard-evidence', 'launch_ledger': root + '/launch-once.json', 'launcher_timeout': 900, 'run_interval': 2, 'probe_budget': 8, 'heartbeat_timeout': 8, 'term_grace': 3}
        (archive / 'effective-launch-configs.json').write_text(json.dumps(configs, indent=2))
        import sys
        sys.path.insert(0,str(shared))
        from dry_schema import check
        agent_paths={h:agents[h]['guard'] for h in hosts}
        proof=check(co,hosts,agent_paths,configs,archive/'dry-string-schema')
        (archive/'dry-call-shape-proof.json').write_text(json.dumps(proof,indent=2))
    except Exception as e:
        error = type(e).__name__ + ': ' + str(e)
        (archive / 'cpu-controller-error.txt').write_text(traceback.format_exc())
    sampler = (shared / 'sampler_remote.py').read_text(encoding='utf-8')
    post = (shared / 'post_remote.py').read_text(encoding='utf-8')
    sampling = []
    posts = []
    if not error:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)

        def observe(h):
            return m['remote'](h, 'RUN_ROOT=' + repr(root) + '\n' + sampler, 2850)
        sampling = [(h, pool.submit(observe, h)) for h in hosts]
        claim.write_text(json.dumps({'tag': tag, 'status': 'GUARDED_ADMISSION', 'archive': str(archive), 'root': root, 'monitor_file': root + '/monitor.json', 'note': 'Timestamped monitor.json proves guard polling; this record alone does not'}))
        def verify_no_start(current,result):
            evidence=[]
            for host in hosts:
                code='ROOT='+repr(root)+'\n'+(shared/'prove_no_launch_remote.py').read_text()
                evidence.append({'host':host,'evidence':m['remote'](host,code,40)})
            directory=archive/('retry-proof-'+uuid.uuid4().hex[:8]);directory.mkdir()
            (directory/'proof.json').write_text(json.dumps({'coordinator_result':result,'hosts':evidence},indent=2))
            return len(evidence)==2 and all(x['evidence']['no_launch_proved'] is True for x in evidence)
        try:
            execution = co['wait_then_run'](m['PRE'], hosts, {h: agents[h]['guard'] for h in hosts}, configs, archive / 'execution', state / 'cann93-deepep-experiment.lock', wait_seconds=1800,verify_not_launched=verify_no_start)
        except BaseException as e:
            error = type(e).__name__ + ': ' + str(e)
            (archive / 'coordinator-error.txt').write_text(traceback.format_exc())
            execution = {'status': 'COORDINATOR_EXCEPTION', 'error': error}
        finally:
            (archive / 'distributed-execution.json').write_text(json.dumps(execution, indent=2))
            for h in hosts:
                try:
                    m['remote'](h, 'import pathlib,json\np=pathlib.Path(' + repr(root + '/sampler.stop') + ');p.write_text("stop");print(json.dumps({"stop_written":True}))', 15)
                except Exception as e:
                    (archive/('sampler-stop-'+h+'.error')).write_text(type(e).__name__+': '+str(e))
            for h, f in sampling:
                try:
                    (archive / ('sampler-' + h + '.json')).write_text(json.dumps(f.result(timeout=20), indent=2))
                except Exception as e:
                    (archive / ('sampler-' + h + '.error')).write_text(type(e).__name__ + ': ' + str(e))
            pool.shutdown(wait=False)

        def read_post(h):
            code = 'RUN_ROOT=' + repr(root) + '\nBASE_GUARD=' + repr(next((x['result']['guard'] for x in deployment if x['host'] == h))) + '\nNONCE=' + repr(tag) + '\n' + post
            outer = 'import subprocess\np=subprocess.run(["/usr/bin/python3","-S","-c",' + repr(code) + '],capture_output=True,text=True,timeout=55)\nassert p.returncode==0,p.stderr[-900:]\nprint(p.stdout)\n'
            try:
                return {'host': h, 'result': m['remote'](h, outer, 65)}
            except Exception as e:
                return {'host': h, 'error': type(e).__name__ + ': ' + str(e)[-700:]}
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
            posts = list(workers.map(read_post, hosts))
    for row in posts:
        h=row['host'];v=row.get('result',{});table=next((x['result']['GIDs'] for x in prepared if x['host']==h),[])
        import re
        mappings=[]
        for line in v.get('provider_socket_addresses',[]):
            match=re.search(r'family=(\d+) ip=([^\s]+)',line)
            if match:
                family,ip=match.groups();hits=[x for x in table if x['IPv6']==ip]
                mappings.append({'family':int(family),'IPv6':ip,'unique_GID1_table_match':family=='10' and len(hits)==1,'matches':hits})
        v['provider_GID1_mapping']=mappings
    (archive / 'post-result-evidence.json').write_text(json.dumps(posts, indent=2))
    report_ok = False
    for row in posts:
        report = row.get('result', {}).get('report') or {}
        results = report.get('results') or []
        if (report.get('status')=='completed' and report.get('world_size')==32 and report.get('case_count')==1 and report.get('result_count')==1 and report.get('all_results_explicitly_passed') is True and report.get('skip_check') is False and report.get('skip_perf_test') is True and report.get('seed')==20261128 and len(results)==1):
            v=results[0];cfg=v.get('config') or {}
            required={'B':32,'M':32,'H':3584,'num_topk':8,'num_experts':384,'dtype':'fp8','fp8_scale_dtype':'int32'}
            report_ok = v.get('route')=='normal' and v.get('correctness')=='passed' and all(cfg.get(k)==value for k,value in required.items()) and v.get('route_sha256')=='06c289d08a9baa2c92ede587578a66862c25ab2fdddb836c5837d3bca95fda25'

    cleanup_ok = len(posts) == 2 and all((x.get('result', {}).get('cleanup_confirmed_now') is True for x in posts))
    active_guards = [g for x in posts for g in x.get('result', {}).get('guard_results', []) if g.get('launcher_started') is True]
    guards_ok = len(active_guards) == 2 and all((g.get('exit_code') == 0 and g.get('cleanup_confirmed') is True and (g.get('samples_acceptable') is True) for g in active_guards))
    fd_ok = len(posts) == 2 and all((x.get('result', {}).get('worker_count', 0) >= 16 and x['result']['worker_soft_limits'] == [65536] for x in posts))
    faults = [v for x in posts for v in x.get('result', {}).get('first_errors', [])]
    fd_mismatch = any(any(v != 65536 for v in x.get('result', {}).get('worker_soft_limits', [])) for x in posts)
    passed = bool(not error and execution and (execution.get('status') == 'PROCESS_EXECUTION_COMPLETE') and report_ok and guards_ok and cleanup_ok and (not fd_mismatch) and (not faults))
    status = execution.get('status') if execution else 'NOT_LAUNCHED_CPU_FAILURE'
    result = {'task_status': 'COMPLETE' if passed else 'FAILED', 'correctness_status': 'PASS' if passed else 'NOT_RUN' if not execution or str(status).startswith('NOT_LAUNCHED') else 'NOT_ACCEPTED', 'execution_status': status, 'reason': execution.get('reason') if execution else None, 'error': error, 'numeric_correctness_and_route_verified': report_ok, 'candidate_guard_sha256': CANDIDATE_SHA, 'optimization_revision':'2609f150a05239855738bdce48bc07e73ba44c64', 'FD_evidence': 'MISMATCH' if fd_mismatch else 'VERIFIED' if fd_ok else 'UNKNOWN', 'cleanup_confirmed': cleanup_ok if posts else None, 'first_errors': faults[:2], 'root': root, 'archive': str(archive), 'LD_PRELOAD': None, 'QP_GID_verified': False, 'performance_sampled': False, 'hosts': []}
    for row in posts:
        v = row.get('result', {})
        result['hosts'].append({'host': row['host'], 'report': {k: (len(x) if k=='results' else x) for k, x in (v.get('report') or {}).items() if k != 'config'}, 'guards': v.get('guard_results', [])[-2:], 'worker_count': v.get('worker_count'), 'worker_soft_limits': v.get('worker_soft_limits'), 'cleanup_confirmed_now': v.get('cleanup_confirmed_now'), 'live_after': v.get('live_after'), 'provider_socket_addresses': v.get('provider_socket_addresses', [])[:1], 'provider_GID1_mapping':v.get('provider_GID1_mapping',[]), 'JIT_compiler_evidence_count': len(v.get('compiler_commands', [])), 'read_error': row.get('error')})
    (archive / 'terminal-summary.json').write_text(json.dumps(result, indent=2))
    claim.write_text(json.dumps({'status': 'RESULT_CAPTURED', 'tag': tag, 'archive': str(archive), 'root': root, 'correctness_status': result['correctness_status'], 'cleanup_confirmed': cleanup_ok if posts else None, 'terminal_summary': str(archive / 'terminal-summary.json')}))
    print(json.dumps(result, ensure_ascii=False))
    if not passed:
        raise SystemExit(1)

if __name__=='__main__':
    try:
        import pathlib,json,hashlib
        files=pathlib.Path(__file__).resolve().parent
        manifest=json.loads((files/'files.sha256.json').read_text())
        for name,sha in manifest.items():assert hashlib.sha256((files/name).read_bytes()).hexdigest()==sha,name
        _execute()
    except SystemExit:raise
    except Exception as exc:
        import traceback,uuid
        dest=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/cann93-deepep-f958288f')/('opt2609-controller-error-'+uuid.uuid4().hex[:8]+'.json')
        result={'correctness_status':'NOT_ACCEPTED','error':type(exc).__name__+': '+str(exc)[-700:],'archive':str(dest),'replay_allowed':False}
        dest.write_text(json.dumps(result,indent=2));dest.with_suffix('.traceback.txt').write_text(traceback.format_exc());print(json.dumps(result));raise SystemExit(1)
