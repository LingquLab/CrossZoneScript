"""Prepare and run P2 ac81daf BS512 correctness + 3x100 graph replay on host188."""
import json, os, pathlib, subprocess, sys

windir = os.environ.get('WINDIR') or 'C:\\Windows'
ssh_exe = str(pathlib.Path(windir) / 'System32' / 'OpenSSH' / 'ssh.exe')
key = str(pathlib.Path(os.environ.get('USERPROFILE') or os.path.expanduser('~')) / '.ssh' / 'id_ed25519_deploy')
opts = [
    '-T', '-o', 'BatchMode=yes', '-o', 'PreferredAuthentications=publickey',
    '-o', 'StrictHostKeyChecking=accept-new', '-o', 'UpdateHostKeys=no',
    '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=4',
    '-i', key, '-o', 'IdentitiesOnly=yes',
]

SRC_184 = r'''
import base64, hashlib, json, pathlib
root = pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
inc = root / 'p2-stage-submit512-v1/candidate-runtime/lib/python3.11/site-packages/deep_ep/include/deep_ep'
expected = {
    'impls/ep/dispatch_ep16.hpp': 'acd42fce60f1483f01fad30fb42bbdc1770a23358609c9b3bc5695267fe8e3cb',
    'layout/ep/ep16_hybrid.hpp': '4f877583484263f8b24eeb253b2298c8a3fd76199152c8b26ae8604175ee4ef8',
}
headers = {}
for rel, digest in expected.items():
    raw = (inc / rel).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == digest, rel
    headers[rel] = base64.b64encode(raw).decode('ascii')
cmd = json.loads(pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host184-v1/ll-st-bs32-m256-clock-v1/test-command-attempt9.json').read_text())
print(json.dumps({'headers': headers, 'cmd': cmd}))
'''

REMOTE_188 = r'''
import base64, concurrent.futures, hashlib, ipaddress, json, os, pathlib, re, shlex, shutil, signal, subprocess, sys, time

def identity(pid):
    try:
        p = pathlib.Path('/proc') / str(pid)
        f = (p / 'stat').read_text().split(') ', 1)[1].split()
        return {'pid': pid, 'ppid': int(f[1]), 'start': f[19], 'state': f[0], 'comm': (p / 'comm').read_text().strip()}
    except (OSError, ValueError, IndexError):
        return None

def snapshot():
    rows = {}
    for p in pathlib.Path('/proc').iterdir():
        if p.name.isdigit():
            row = identity(int(p.name))
            if row:
                rows[row['pid']] = row
    return rows

def descendants(parent, rows):
    pending = [parent]
    found = set()
    while pending:
        p = pending.pop()
        children = [pid for pid, row in rows.items() if row['ppid'] == p and pid not in found]
        found.update(children)
        pending.extend(children)
    return found

def query(i):
    p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(i)], capture_output=True, text=True, timeout=12)
    if p.returncode:
        return {'device': i, 'query_error': p.returncode}
    return {'device': i, 'pids': [int(x) for x in re.findall(r'Process id\s*:\s*(\d+)', p.stdout)]}

def foreign_npu_processes(launcher):
    if not hasattr(foreign_npu_processes, 'known'):
        foreign_npu_processes.known = {}
        foreign_npu_processes.missing = {}
    known = foreign_npu_processes.known
    missing = foreign_npu_processes.missing
    before = snapshot()
    own_before = descendants(launcher, before) | {launcher}
    for pid in own_before:
        if pid in before:
            known[pid] = before[pid]['start']
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        devices = list(pool.map(query, range(16)))
    after = snapshot()
    own_after = descendants(launcher, after) | {launcher}
    for pid in own_after:
        if pid in after:
            known[pid] = after[pid]['start']
    foreign = []
    for row in devices:
        if row.get('query_error'):
            foreign.append(row)
            continue
        for pid in row['pids']:
            current = after.get(pid)
            if pid in own_before or pid in own_after:
                continue
            if pid in known and (current is None or current['start'] == known[pid]):
                continue
            if current is None:
                missing[pid] = missing.get(pid, 0) + 1
                if missing[pid] < 3:
                    continue
                foreign.append({'device': row['device'], 'pid': pid, 'classification': 'unresolved_occupancy_after_three_samples'})
            else:
                foreign.append({'device': row['device'], 'pid': pid, 'identity': current})
    return foreign

payload = json.loads(PAYLOAD_STR)
headers_b64 = payload['headers']
REF_CMD = payload['cmd']

donor_root = pathlib.Path('/root/deepep-build-validation/ep16-fused-rdma-a2c66dc-host188-v2')
assert (donor_root / 'prepare-receipt.json').is_file(), 'Missing donor prepare-receipt on host188'
donor_cfg = json.loads((donor_root / 'prepare-receipt.json').read_text())
assert donor_cfg['status'] == 'PREPARED'

d = pathlib.Path('/root/deepep-build-validation/ep16-p2-ac81daf-host188-v1')
assert not d.exists(), 'Inspect existing ep16-p2-ac81daf-host188-v1 before retrying'
d.mkdir()
receipt = d / 'receipt.json'
state = {
    'status': 'RUNNING', 'host': '90.90.93.188', 'cann': donor_cfg['cann'], 'sdk': donor_cfg['sdk'],
    'candidate_revision': 'ac81daf2dc25e6e080567f598b1515fd6b9c043f',
    'capacity': 512, 'profiling_enabled': False, 'cases': []
}

def save():
    tmp = receipt.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(receipt)

def all_idle_now():
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        rows = list(pool.map(query, range(16)))
    return all(not r.get('query_error') and not r['pids'] for r in rows)

def wait_idle(timeout_s=120):
    deadline = time.monotonic() + timeout_s
    while True:
        if all_idle_now():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(5)

def clean(text):
    return re.sub(r'[\x00-\x08\x0b-\x1f]', '', text)

changed = []
target_ip = None
save()
try:
    state['stage'] = 'prepare_runtime'
    save()
    runtime = d / 'runtime'
    shutil.copytree(donor_root / 'runtime', runtime, symlinks=True)
    site = runtime / 'lib/python3.11/site-packages'
    inc = site / 'deep_ep/include/deep_ep'
    expected = {
        'impls/ep/dispatch_ep16.hpp': 'acd42fce60f1483f01fad30fb42bbdc1770a23358609c9b3bc5695267fe8e3cb',
        'layout/ep/ep16_hybrid.hpp': '4f877583484263f8b24eeb253b2298c8a3fd76199152c8b26ae8604175ee4ef8',
    }
    verified = {}
    for rel, digest in expected.items():
        raw = base64.b64decode(headers_b64[rel])
        assert hashlib.sha256(raw).hexdigest() == digest
        dest = inc / rel
        assert dest.resolve().is_relative_to(runtime.resolve())
        dest.write_bytes(raw)
        verified[rel] = hashlib.sha256(dest.read_bytes()).hexdigest()
        assert verified[rel] == digest
    state['published_headers_sha256'] = verified
    test_script = pathlib.Path(donor_cfg['test_script'])
    test_sha = hashlib.sha256(test_script.read_bytes()).hexdigest()
    assert test_sha == '2e52ee10716210e06c5ce8ddb1ace4ebabd50db0c93e3402fb1bf409b9995560'
    state['test_script_sha256'] = test_sha

    python_bin = str(runtime / 'bin/python')
    probe = 'import importlib.util,json,pathlib; print(json.dumps([str(pathlib.Path(importlib.util.find_spec(x).origin).parent/"lib") for x in ("torch","torch_npu")]))'
    q = subprocess.run([python_bin, '-c', probe], capture_output=True, text=True, timeout=30)
    assert q.returncode == 0, 'Lib probe failed: ' + q.stderr[-400:]
    lib_paths = json.loads(q.stdout) + [donor_cfg['sdk'] + '/lib']
    py_path = str(donor_root / 'test-deps-v2') + ':' + str(site)

    state['stage'] = 'occupancy_before_launch'
    save()
    assert wait_idle(60), '16 NPUs not idle (sample 1)'
    time.sleep(2)
    assert all_idle_now(), '16 NPUs not idle (sample 2)'

    state['stage'] = 'preflight_import_and_arange'
    save()
    preflight_code = (
        'import pytest, torch, torch_npu, deep_ep; '
        'from deep_ep._native import require_native; '
        'n = require_native("preflight"); '
        'assert n.low_latency_clock_wait_schema == 2 and n.low_latency_clock_wait_record_stride_bytes == 128 and n.low_latency_clock_wait_arg_bytes == 40; '
        'assert deep_ep.__file__.startswith(' + repr(str(site)) + '); '
        'torch.npu.set_device(0); '
        't = torch.arange(16, device="npu", dtype=torch.int32); '
        'assert int(t.sum().cpu()) == 120; '
        'print("preflight_and_arange_pass")'
    )
    pre_shell = (
        'set -e\n'
        'source ' + shlex.quote(donor_cfg['cann'] + '/set_env.sh') + ' >/dev/null 2>&1\n'
        'export TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'
        'export PYTHONPATH=' + shlex.quote(py_path) + '\n'
        'export LD_LIBRARY_PATH=' + shlex.quote(':'.join(lib_paths)) + ':${LD_LIBRARY_PATH:-}\n'
        + shlex.join([python_bin, '-c', preflight_code])
    )
    q = subprocess.run(['bash', '--noprofile', '--norc', '-c', pre_shell], capture_output=True, text=True, timeout=90)
    (d / 'preflight.stdout.log').write_text(q.stdout)
    (d / 'preflight.stderr.log').write_text(q.stderr)
    assert q.returncode == 0 and 'preflight_and_arange_pass' in q.stdout, 'Preflight failed: ' + clean(q.stderr)[-800:]
    state['preflight'] = 'PASS'
    save()

    assert wait_idle(30), 'Not idle after preflight'
    mac = pathlib.Path('/sys/class/net/enP1s107f0/address').read_text().strip()
    gid = pathlib.Path('/sys/class/infiniband/hrn5_7/ports/1/gids/1').read_text().strip()
    mapped = ipaddress.IPv6Address(gid).ipv4_mapped
    assert mapped is not None and int(mapped) != 0, 'No IPv4 GID1'
    target_ip = str(mapped)
    for iface in ('ens100f0', 'ens101f0', 'ens102f0', 'ens103f0', 'enP1s104f0', 'enP1s105f0', 'enP1s106f0'):
        q = subprocess.run(['ip', '-j', 'neigh', 'show', 'to', target_ip, 'dev', iface], capture_output=True, text=True, check=True)
        prior = json.loads(q.stdout)
        if prior and any(item.get('state') != ['FAILED'] for item in prior):
            assert all(item.get('lladdr') == mac for item in prior), f'Existing neighbor differs on {iface}'
            continue
        subprocess.run(['ip', 'neigh', 'replace', target_ip, 'lladdr', mac, 'nud', 'permanent', 'dev', iface], capture_output=True, check=True)
        changed.append(iface)

    name = 'candidate-bs512-m512-p2stagesubmit188-v1'
    case_dir = d / name
    case_dir.mkdir()
    row = {'variant': 'candidate', 'batch': 512, 'status': 'RUNNING', 'started': time.time()}
    state['stage'] = 'candidate.bs512'
    state['cases'].append(row)
    save()

    args = list(REF_CMD['argv'])
    args[0] = python_bin
    args[2] = str(test_script)
    args.append('--skip-perf-test')
    args.extend(['--correctness-repeats', '12'])
    if '--clock-align-replays' in args:
        args[args.index('--clock-align-replays') + 1] = '3'
    else:
        args.extend(['--clock-align-replays', '3'])
    for key, val in {
        '--num-tokens': '512', '--num-max-tokens-per-rank': '512',
        '--output-dir': str(case_dir / 'output'), '--run-name': name,
        '--master-port': '27942', '--shmem-port': '27943',
        '--clock-align-lead-us': '10000000', '--clock-align-interval-us': '1000'
    }.items():
        args[args.index(key) + 1] = val

    exports = dict(REF_CMD['exports'])
    exports.update(
        PYTHONPATH=py_path, MASTER_PORT='27942', DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:27943',
        DEEPEP_UBX_RDMA_GID_INDEX='1', DEEPEP_LL_RUN_REVISION=state['candidate_revision'],
        DEEPEP_LL_RUN_DIRTY='0', EP_JIT_CACHE_DIR=str(d / 'jit-cache'),
        OUTPUT_DIR=str(case_dir / 'output'), SHMEM_LOG_PATH=str(case_dir / 'shmem-logs'),
        ASCEND_HOME_PATH=donor_cfg['cann'], SHMEM_ROOT=donor_cfg['sdk'], TORCH_DEVICE_BACKEND_AUTOLOAD='0'
    )
    (case_dir / 'shmem-logs').mkdir()
    (case_dir / 'command.json').write_text(json.dumps({'argv': args, 'exports': exports}, indent=2))

    prefix = (
        'set -e\n'
        'source ' + shlex.quote(donor_cfg['cann'] + '/set_env.sh') + ' >/dev/null 2>&1\n'
        'unset PYTHONPATH RANK WORLD_SIZE LOCAL_RANK DEEPEP_LL_INIT_TRACE\n'
        'ulimit -Sn 65536\n'
    )
    for k, v in exports.items():
        prefix += 'export ' + k + '=' + shlex.quote(v) + '\n'
    prefix += 'export LD_LIBRARY_PATH=' + shlex.quote(':'.join(lib_paths)) + ':${LD_LIBRARY_PATH:-}\n'

    with (case_dir / 'stdout.log').open('w') as out, (case_dir / 'stderr.log').open('w') as err:
        p = subprocess.Popen(['bash', '--noprofile', '--norc', '-c', prefix + shlex.join(args)],
                             cwd=case_dir, stdout=out, stderr=err, start_new_session=True)
        row['pid'] = p.pid
        save()
        try:
            deadline = time.monotonic() + 720
            row['occupancy_samples'] = 0
            while p.poll() is None:
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(p.args, 720)
                foreign = foreign_npu_processes(p.pid)
                row['occupancy_samples'] += 1
                if p.poll() is not None:
                    break
                if foreign:
                    row['external_interference'] = foreign
                    state['stopped_for_interference'] = True
                    save()
                    raise subprocess.TimeoutExpired(p.args, 720)
                save()
                time.sleep(5)
            rc = p.returncode
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
            rc = 124

    row.update(exit_code=rc, elapsed_seconds=round(time.time() - row['started'], 2))
    report_file = case_dir / 'output' / name / 'summary.json'
    if rc == 0 and report_file.is_file():
        report = json.loads(report_file.read_text())
        assert report['status'] == 'completed' and report['world_size'] == 16 and report['result_count'] == 1
        res = report['results'][0]
        assert res['correctness'] == 'passed'
        acc = res['clock_alignment']['acceptance']
        assert all(acc[k] for k in ('records_complete', 'all_cores_waited', 'no_early_release'))
        assert acc['count_outputs_checked'] == 100 and acc['replays_verified'] == 3
        row.update(status='PASS', correctness='passed', clock_acceptance=acc, correctness_repeats=12, summary_file=str(report_file))
    else:
        row['status'] = 'FAIL'
        row['error'] = clean((case_dir / 'stderr.log').read_text(errors='replace'))[-1000:] if (case_dir / 'stderr.log').is_file() else 'no stderr'
    row['posttest_idle'] = wait_idle(120)
    if not row['posttest_idle']:
        state['stopped_for_occupancy'] = True
    state['stage'] = 'finished'
    state['status'] = 'PASS' if row['status'] == 'PASS' and row['posttest_idle'] and not state.get('stopped_for_interference') else 'FAIL'
except Exception as exc:
    state.update(status='ERROR', error=type(exc).__name__ + ': ' + clean(str(exc))[:700])
finally:
    failures = []
    for iface in changed:
        q = subprocess.run(['ip', 'neigh', 'del', target_ip, 'dev', iface], capture_output=True)
        if q.returncode:
            failures.append(iface)
    state['neighbor_cleanup'] = {'removed': changed, 'failures': failures}
    if failures:
        state['status'] = 'CLEANUP_ERROR'
    save()

brief = {k: state.get(k) for k in ('status', 'host', 'cann', 'candidate_revision', 'published_headers_sha256',
                                   'preflight', 'stopped_for_occupancy', 'stopped_for_interference',
                                   'cases', 'neighbor_cleanup', 'error', 'profiling_enabled') if k in state}
for r in brief['cases']:
    r.pop('pid', None)
print(json.dumps(brief, ensure_ascii=True, separators=(',', ':')))
if state['status'] != 'PASS':
    raise SystemExit(1)
'''

q = subprocess.run([ssh_exe, *opts, 'root@90.90.93.184', 'python3 -'], input=SRC_184, text=True, capture_output=True, timeout=60)
if q.returncode != 0:
    sys.stderr.write('Fetch P2 headers from .184 failed: ' + q.stderr[-500:])
    sys.exit(1)

full_remote = 'PAYLOAD_STR=' + repr(q.stdout) + '\n' + REMOTE_188
p = subprocess.run([ssh_exe, *opts, 'root@90.90.93.188', 'python3 -'], input=full_remote, text=True, capture_output=True, timeout=960)
if p.stdout.strip():
    print(p.stdout.strip())
if p.returncode != 0:
    detail = (p.stdout.strip() + ' ' + p.stderr.strip())[-1800:]
    sys.stderr.write(detail)
    sys.exit(p.returncode)
