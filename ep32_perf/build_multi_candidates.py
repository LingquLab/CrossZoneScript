"""Parameterized CPU-only multi-candidate builder (e.g. o3, o4, cq_tail) on verified fresh CANN 9.3.0 SDK."""
import pathlib, json, runpy, uuid, concurrent.futures, re, sys, subprocess

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import build_o1o5_candidate as boc

HOSTS = boc.HOSTS
DEFAULT_REPO = boc.DEFAULT_REPO
DEFAULT_ANCESTOR = boc.DEFAULT_ANCESTOR
DEFAULT_LAUNCHER_SHA = boc.DEFAULT_LAUNCHER_SHA


def validate_multi_build_args(args):
    cands = args.get('candidates')
    assert isinstance(cands, list) and 1 <= len(cands) <= 8, 'candidates must be a non-empty list (1..8)'
    seen_labels = set()
    normalized = []
    for item in cands:
        assert isinstance(item, dict), 'each candidate must be a dict'
        cfg = boc.validate_build_args(item)
        assert cfg['label'] not in seen_labels, 'duplicate label: ' + cfg['label']
        seen_labels.add(cfg['label'])
        normalized.append(cfg)
    hosts = args.get('hosts', HOSTS)
    assert isinstance(hosts, list) and hosts and len(set(hosts)) == len(hosts)
    assert all(h in HOSTS for h in hosts)
    return {'candidates': normalized, 'hosts': hosts}


def main():
    parsed = validate_multi_build_args(boc.load_args())
    hosts = parsed['hosts']
    perf_assets = pathlib.Path(__file__).resolve().parent
    opt_assets = perf_assets.parent / 'opt_native93'
    pins = json.loads((opt_assets / 'pins.json').read_text(encoding='utf-8'))

    state = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    series = state / 'cann93-deepep-f958288f'
    receipt_id = boc.load_args().get('receipt_id')
    assert isinstance(receipt_id, str) and re.fullmatch(r'[a-z0-9_-]{1,70}', receipt_id)
    once = series / (receipt_id + '-once.json')
    with once.open('x', encoding='utf-8') as f:
        json.dump({'hosts': hosts, 'candidates': parsed['candidates'], 'status': 'CLAIMED'}, f)
    batch_tag = uuid.uuid4().hex[:10]
    batch_name = 'cann93-multi-' + batch_tag
    batch_archive = series / batch_name
    batch_archive.mkdir()
    batch_marker_name = batch_name + '-active.json'
    batch_marker = series / batch_marker_name
    once.write_text(json.dumps({'hosts': hosts, 'batch_marker': str(batch_marker), 'status': 'CLAIMED'}), encoding='utf-8')

    rows = json.loads((series / 'cann93-all-source-5ce4548d/server86-source-resume-results-45ab0392.json').read_text(encoding='utf-8'))
    byhost = {x['host']: x['result'] for x in rows}
    assert all(byhost[h]['status'] == 'FRESH_CANN93_SHMEM_NATIVE_RUNTIME_CPU_PASS' and byhost[h]['CPU']['CANN']['version'] == '9.3.0' for h in hosts)
    expected_libs = byhost[hosts[0]]['CPU']['bundled_libraries']
    assert len(expected_libs) == 4 and all(expected_libs == byhost[h]['CPU']['bundled_libraries'] for h in hosts)

    deployment = {x['host']: x['result'] for x in json.loads((series / 'monitor-deployment.json').read_text(encoding='utf-8'))}
    m = runpy.run_path(str(state / 'productfa10-performance-driver.py'))
    cpu_probe_src = (opt_assets / 'cpu_probe.py').read_text(encoding='utf-8')
    remote_src = (perf_assets / 'build_o1o5_cpu_remote.py').read_text(encoding='utf-8')

    batch_summary = {
        'CPU_build_all_pass': False,
        'device_launch': False,
        'correctness_tested': False,
        'performance_tested': False,
        'batch_marker_name': batch_marker_name,
        'batch_archive': str(batch_archive),
        'candidates': {},
    }
    batch_marker.write_text(json.dumps({'status': 'CPU_BUILD_PREPARING', 'batch_archive': str(batch_archive), 'candidates': {}}, indent=2), encoding='utf-8')

    all_passed = True
    for cfg in parsed['candidates']:
        label = cfg['label']
        tag = uuid.uuid4().hex[:12]
        name = 'cann93-' + label + '-' + tag
        archive = series / name
        archive.mkdir()
        root = '/root/deepep-build-validation/' + name
        marker_name = name + '-active.json'
        marker = series / marker_name

        def one(host):
            values = {
                'ROOT': root,
                'SOURCE_BUNDLE': boc.load_args().get('source_bundles', {}).get(label),
                'LABEL': label,
                'REVISION': cfg['revision'],
                'REPOSITORY': cfg['repository'],
                'REF': cfg['ref'],
                'EXPECTED_ANCESTOR': cfg['expected_ancestor'],
                'EXPECTED_LAUNCHER_SHA': cfg['expected_launcher_sha256'],
                'PINS_DEPS': pins['dependencies'],
                'SDK_BUILD_ROOT': pins['sdk_build_root'],
                'BASE_GUARD': deployment[host]['guard'],
                'EXPECTED_LIBRARIES': expected_libs,
                'CPU_PROBE': cpu_probe_src,
            }
            code = ''.join(k + '=' + repr(v) + '\n' for k, v in values.items()) + remote_src
            outer = (
                'import subprocess, time, json\n'
                'p = subprocess.Popen([' + repr(deployment[host]['agent_python']) + ', "-S", "-c", ' + repr(code) + '], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)\n'
                'began = time.monotonic()\n'
                'beat = 0\n'
                'while p.poll() is None:\n'
                '    if time.monotonic() - began > 2400:\n'
                '        p.kill(); break\n'
                '    beat += 1\n'
                '    print(json.dumps({"heartbeat": beat, "elapsed": round(time.monotonic() - began, 1)}), flush=True)\n'
                '    try:\n'
                '        p.wait(timeout=5)\n'
                '    except subprocess.TimeoutExpired:\n'
                '        pass\n'
                'out_s, err_s = p.communicate(timeout=30)\n'
                'assert p.returncode == 0, "rc=%s stderr=%s" % (p.returncode, err_s[-1200:])\n'
                'print(out_s.strip().splitlines()[-1], flush=True)\n'
            )
            try:
                cmd = list(m['PRE']) + [
                    '-o', 'ServerAliveInterval=10',
                    '-o', 'ServerAliveCountMax=6',
                    '-o', 'TCPKeepAlive=yes',
                    'root@' + host, 'python3 -u -',
                ]
                proc = subprocess.run(cmd, input=outer, capture_output=True, text=True, timeout=2500)
                assert proc.returncode == 0, 'ssh_rc=%s stderr=%s stdout_tail=%s' % (proc.returncode, proc.stderr[-800:], proc.stdout[-300:])
                lines = [l for l in proc.stdout.splitlines() if l.strip()]
                return {'host': host, 'result': json.loads(lines[-1])}
            except Exception as exc:
                return {'host': host, 'transport_error': type(exc).__name__ + ': ' + str(exc)[-600:], 'root': root, 'replay_allowed': False}

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(one, hosts))

        results_file = archive / 'full-build-results.json'
        results_file.write_text(json.dumps(results, indent=2), encoding='utf-8')
        passed = len(results) == len(hosts) and all(
            x.get('result', {}).get('status') == 'SINGLE_CANDIDATE_FRESH_CANN93_CPU_PASS'
            and x.get('result', {}).get('protected_state_unchanged') is True
            for x in results
        )
        if not passed:
            all_passed = False

        wheel_hashes = {}
        host_briefs = []
        for row in results:
            v = row.get('result', {})
            cands_res = v.get('candidates', [])
            if len(cands_res) == 1 and cands_res[0].get('wheel_sha256'):
                wheel_hashes[row['host']] = cands_res[0]['wheel_sha256']
            host_briefs.append({
                'host': row['host'],
                'status': v.get('status'),
                'failed_phase': v.get('failed_phase'),
                'error': v.get('error', row.get('transport_error')),
                'protected_state_unchanged': v.get('protected_state_unchanged'),
                'wheel_sha256': wheel_hashes.get(row['host']),
                'launcher_sha256': cands_res[0].get('launcher_sha256') if len(cands_res) == 1 else None,
            })

        marker.write_text(json.dumps({
            'status': 'CPU_BUILD_COMPLETE' if passed else 'CPU_BUILD_FAILED_RECOVERY_REQUIRED',
            'label': label,
            'revision': cfg['revision'],
            'repository': cfg['repository'],
            'ref': cfg['ref'],
            'root': root,
            'archive': str(archive),
            'results': str(results_file),
            'wheel_hashes': wheel_hashes,
            'device_launch': False,
        }, indent=2), encoding='utf-8')

        batch_summary['candidates'][label] = {
            'CPU_build_pass': passed,
            'revision': cfg['revision'],
            'marker_name': marker_name,
            'root': root,
            'wheel_hashes': wheel_hashes,
            'hosts': host_briefs,
        }
        batch_marker.write_text(json.dumps({
            'status': 'CPU_BUILD_IN_PROGRESS',
            'batch_archive': str(batch_archive),
            'candidates': {k: {'marker_name': v['marker_name'], 'revision': v['revision'], 'CPU_build_pass': v['CPU_build_pass'], 'wheel_hashes': v['wheel_hashes']} for k, v in batch_summary['candidates'].items()},
            'device_launch': False,
        }, indent=2), encoding='utf-8')

    batch_summary['CPU_build_all_pass'] = all_passed
    batch_marker.write_text(json.dumps({
        'status': 'CPU_BUILD_COMPLETE' if all_passed else 'CPU_BUILD_PARTIAL_OR_FAILED',
        'batch_archive': str(batch_archive),
        'candidates': {k: {'marker_name': v['marker_name'], 'revision': v['revision'], 'CPU_build_pass': v['CPU_build_pass'], 'wheel_hashes': v['wheel_hashes']} for k, v in batch_summary['candidates'].items()},
        'device_launch': False,
    }, indent=2), encoding='utf-8')
    (batch_archive / 'terminal-summary.json').write_text(json.dumps(batch_summary, indent=2), encoding='utf-8')
    print(json.dumps(batch_summary, ensure_ascii=False))
    if not all_passed:
        raise SystemExit(1)


if __name__ == '__main__':
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        print(json.dumps({
            'CPU_build_all_pass': False,
            'device_launch': False,
            'error': type(exc).__name__ + ': ' + str(exc)[-600:],
            'replay_allowed': False,
        }, ensure_ascii=False))
        raise SystemExit(1)
