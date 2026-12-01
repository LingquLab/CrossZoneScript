"""Parameterized CPU-only build entry for O1+O5 (or any 807-descendant commit) against verified fresh CANN 9.3.0 SDK."""
import pathlib, json, hashlib, runpy, uuid, concurrent.futures, re, sys, subprocess

HOSTS = ['90.90.93.83', '90.90.93.86']
DEFAULT_REPO = 'https://github.com/qizhiliu0639/DeepEP.git'
DEFAULT_ANCESTOR = '807f9349393606511390db7a35f004517ab34116'
DEFAULT_LAUNCHER_SHA = '9e526dc5e2ae84e46520bfb45ba880e83ba8359cde8a86c54273beaa7143e482'


def load_args():
    files = pathlib.Path(__file__).resolve().parent
    arg_file = files.parent.parent / 'args.json'
    if arg_file.is_file():
        return json.loads(arg_file.read_text(encoding='utf-8'))
    if len(sys.argv) > 1:
        return json.loads(sys.argv[1])
    return {}


def validate_build_args(args):
    rev = args.get('revision', '')
    assert isinstance(rev, str) and re.fullmatch(r'[0-9a-f]{40}', rev), 'revision must be a 40-char lowercase hex commit SHA'
    label = args.get('label', 'o1o5')
    assert isinstance(label, str) and re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,31}', label), 'invalid label'
    assert label not in ('2609', '807', '2dac'), 'label must be distinct from existing baseline labels'
    repo = args.get('repository', DEFAULT_REPO)
    assert isinstance(repo, str) and repo.startswith('https://'), 'repository must be an https URL'
    ref = args.get('ref')
    if ref is not None:
        assert isinstance(ref, str) and ref and not ref.startswith('-'), 'invalid ref'
    ancestor = args.get('expected_ancestor', DEFAULT_ANCESTOR)
    if ancestor is not None:
        assert isinstance(ancestor, str) and re.fullmatch(r'[0-9a-f]{40}', ancestor), 'invalid expected_ancestor'
    launcher_sha = args.get('expected_launcher_sha256', DEFAULT_LAUNCHER_SHA)
    if launcher_sha is not None:
        assert isinstance(launcher_sha, str) and re.fullmatch(r'[0-9a-f]{64}', launcher_sha), 'invalid expected_launcher_sha256'
    return {
        'revision': rev,
        'label': label,
        'repository': repo,
        'ref': ref,
        'expected_ancestor': ancestor,
        'expected_launcher_sha256': launcher_sha,
    }


def main():
    cfg = validate_build_args(load_args())
    perf_assets = pathlib.Path(__file__).resolve().parent
    opt_assets = perf_assets.parent / 'opt_native93'
    pins = json.loads((opt_assets / 'pins.json').read_text(encoding='utf-8'))

    state = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    series = state / 'cann93-deepep-f958288f'
    tag = uuid.uuid4().hex[:12]
    name = 'cann93-' + cfg['label'] + '-' + tag
    archive = series / name
    archive.mkdir()
    root = '/root/deepep-build-validation/' + name
    marker_name = name + '-active.json'
    marker = series / marker_name
    with marker.open('x', encoding='utf-8') as f:
        json.dump({
            'status': 'CPU_BUILD_PREPARING',
            'label': cfg['label'],
            'revision': cfg['revision'],
            'repository': cfg['repository'],
            'ref': cfg['ref'],
            'root': root,
            'archive': str(archive),
            'device_launch': False,
        }, f)

    rows = json.loads((series / 'cann93-all-source-5ce4548d/server86-source-resume-results-45ab0392.json').read_text(encoding='utf-8'))
    byhost = {x['host']: x['result'] for x in rows}
    assert all(byhost[h]['status'] == 'FRESH_CANN93_SHMEM_NATIVE_RUNTIME_CPU_PASS' and byhost[h]['CPU']['CANN']['version'] == '9.3.0' for h in HOSTS)
    expected_libs = byhost[HOSTS[0]]['CPU']['bundled_libraries']
    assert len(expected_libs) == 4 and expected_libs == byhost[HOSTS[1]]['CPU']['bundled_libraries']

    deployment = {x['host']: x['result'] for x in json.loads((series / 'monitor-deployment.json').read_text(encoding='utf-8'))}
    m = runpy.run_path(str(state / 'productfa10-performance-driver.py'))
    cpu_probe_src = (opt_assets / 'cpu_probe.py').read_text(encoding='utf-8')
    remote_src = (perf_assets / 'build_o1o5_cpu_remote.py').read_text(encoding='utf-8')

    def one(host):
        values = {
            'ROOT': root,
            'LABEL': cfg['label'],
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
        results = list(pool.map(one, HOSTS))

    results_file = archive / 'full-build-results.json'
    results_file.write_text(json.dumps(results, indent=2), encoding='utf-8')
    passed = len(results) == 2 and all(
        x.get('result', {}).get('status') == 'SINGLE_CANDIDATE_FRESH_CANN93_CPU_PASS'
        and x.get('result', {}).get('protected_state_unchanged') is True
        for x in results
    )

    wheel_hashes = {}
    summary = {
        'CPU_build_all_pass': passed,
        'device_launch': False,
        'correctness_tested': False,
        'performance_tested': False,
        'label': cfg['label'],
        'revision': cfg['revision'],
        'marker_name': marker_name,
        'root': root,
        'archive': str(archive),
        'hosts': [],
    }
    for row in results:
        v = row.get('result', {})
        cands = v.get('candidates', [])
        if len(cands) == 1 and cands[0].get('wheel_sha256'):
            wheel_hashes[row['host']] = cands[0]['wheel_sha256']
        summary['hosts'].append({
            'host': row['host'],
            'status': v.get('status'),
            'failed_phase': v.get('failed_phase'),
            'error': v.get('error', row.get('transport_error')),
            'protected_state_unchanged': v.get('protected_state_unchanged'),
            'candidates': [
                {
                    'label': c['label'],
                    'revision': c['revision'],
                    'parent': c.get('parent'),
                    'launcher_sha256': c.get('launcher_sha256'),
                    'status': c['status'],
                    'wheel_sha256': c.get('wheel_sha256'),
                    'native_libraries': (c.get('CPU') or {}).get('native_libraries'),
                    'python': c.get('python'),
                }
                for c in cands
            ],
        })
    summary['wheel_hashes'] = wheel_hashes

    marker.write_text(json.dumps({
        'status': 'CPU_BUILD_COMPLETE' if passed else 'CPU_BUILD_FAILED_RECOVERY_REQUIRED',
        'label': cfg['label'],
        'revision': cfg['revision'],
        'repository': cfg['repository'],
        'ref': cfg['ref'],
        'root': root,
        'archive': str(archive),
        'results': str(results_file),
        'wheel_hashes': wheel_hashes,
        'device_launch': False,
    }, indent=2), encoding='utf-8')
    (archive / 'terminal-summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))
    if not passed:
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
