"""Restore absent advisory lock files, then run two retained CCU send cases."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import base64
import fcntl
import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
import time

ROOT = Path('/home/ma-user/work/pr252-b12d6fac/ma-0')
RUNNER_SHA = 'f4b9100253256d2b0de827131b3e7fc5a952ef7d35d460886869f41a7bb5b09c'
process = None
interrupted = False
active_runner = ROOT / 'dispatch_remote.py'


def stop_owned(sig, frame):
    global interrupted
    interrupted = True
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def query_is_idle(device, code, text):
    has_header = bool(re.search(r'^\s*NPU ID\s*:\s*' + str(device) + r'\s*$', text, re.M))
    has_process = bool(re.search(r'Process id\s*:\s*\d+', text))
    has_error = bool(re.search(r'\b(error|failed|invalid|unsupported)\b', text, re.I))
    return code == 0 and has_header and not has_process and not has_error


def occupancy(deadline=None):
    def query(device):
        timeout = 15 if deadline is None else max(0.1, min(15, deadline - time.monotonic()))
        try:
            query = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                                   capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {'device': device, 'idle': False, 'queryTimedOut': True}
        pids = re.findall(r'Process id\s*:\s*(\d+)', query.stdout)
        return {'device': device, 'exitCode': query.returncode,
                'idle': query_is_idle(device, query.returncode, query.stdout),
                'processCount': len(pids)}
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(query, range(8)))


def prepare_locks():
    # Never unlink/truncate a lock, since its inode is the synchronization object.
    paths = [Path('/tmp/tilexr-ccu-host.lock')]
    parent = Path('/tmp/shmem-benchmark-npu-locks')
    if parent.exists():
        assert parent.is_dir() and not parent.is_symlink(), 'unsafe lock directory'
    else:
        parent.mkdir(mode=0o755)
    paths.extend(parent / ('npu-%d.lock' % device) for device in range(8))
    records, descriptors = [], []
    try:
        for path in paths:
            existed = path.exists()
            fd = os.open(str(path), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o666)
            descriptors.append(fd)
            info = os.fstat(fd)
            assert stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'unsafe lock inode'
            assert os.stat(str(path), follow_symlinks=False).st_ino == info.st_ino
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            records.append({'path': str(path), 'created': not existed, 'lockAvailable': True})
    finally:
        for fd in reversed(descriptors):
            os.close(fd)
    return records


def run_case(name, rows, packet):
    global process
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('PR252_', 'MOONEP_CCU_', 'TILEXR_')) and k != 'LD_PRELOAD'}
    env.update(PR252_ROOTINFO_PATH=str(ROOT / 'rootinfo-eid-only.json'),
               PR252_PACKET_TOKENS=str(packet))
    command = ['bash', '-c',
               'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && exec python3 "$@"',
               'ccu-retest', str(active_runner), name,
               'pipeline-reference', 'ccu', str(rows), '2']
    with (ROOT / (name + '.stdout')).open('x') as out, (ROOT / (name + '.stderr')).open('x') as err:
        process = subprocess.Popen(command, stdout=out, stderr=err, env=env, start_new_session=True)
        try:
            code = process.wait(timeout=760)
        except subprocess.TimeoutExpired:
            stop_owned(signal.SIGTERM, None)
            process.wait(timeout=100)
            raise RuntimeError('runner deadline reached; inspect saved cleanup')
    path = ROOT / 'runs' / name / 'result.json'
    data = json.loads(path.read_text())
    fields = ('case', 'transport', 'rows', 'samples', 'deviceTestsRun', 'exitCodes',
              'cleanupConfirmed', 'rankChecks', 'configurationRows', 'remainingOwnedPids',
              'errorClass', 'detail', 'forcedExit', 'incompleteExecution', 'terminationUnconfirmed')
    entry = {key: data[key] for key in fields if key in data}
    entry.update(runnerExitCode=code, packetTokens=packet, savedResult=str(path))
    return data, entry


def validate(data, entry):
    assert entry['runnerExitCode'] == 0 and data.get('deviceTestsRun'), 'CCU case did not complete successfully'
    assert data.get('cleanupConfirmed') and data.get('exitCodes') == [0] * 8, 'CCU cleanup or rank exit failed'
    checks = data.get('rankChecks', [])
    assert len(checks) == 8 and all(
        c['payloadGuardStatusPassed'] and c['exitMarkerPassed'] and
        c['cleanupCallsPassed'] and c['ccuContextCleanupPassed'] for c in checks)
    samples = json.loads((Path(entry['savedResult']).parent / 'samples.json').read_text())
    assert len(samples) == 16
    assert all(not any(s[k] for k in ('bad', 'guardBad', 'status', 'kernelStatus')) for s in samples)
    assert all(all(s['tx%d' % peer] == (0 if peer == s['rank'] else data['rows'] * 7168)
                   for peer in range(8)) for s in samples), 'remote TX byte count mismatch'
    entry.update(remoteTxBytesVerified=True, rankSamplesVerified=len(samples))


def main():
    global active_runner
    args = json.loads(base64.b64decode(sys.argv[1]))
    assert args in ({'attempt': 2}, {'attempt': 3}, {'attempt': 4})
    attempt = args['attempt']
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop_owned)
    report = ROOT / ('ccu-send-retest-20261201-r%d.json' % attempt)
    assert not report.exists(), 'attempt already has evidence; do not replay'
    result = {'host': 'ma-0', 'status': 'failed', 'devices': list(range(8)),
              'purpose': 'CCU real data transmission correctness retest',
              'deviceTestsRun': False, 'runs': [], 'savedResult': str(report)}
    # Claim this attempt before making any change; existing attempts stay intact.
    with report.open('x') as output:
        json.dump(result, output)
    try:
        old = json.loads((ROOT / 'runs/ccu-retest-20261201-small-r1/result.json').read_text())
        assert old['deviceTestsRun'] is False and not old.get('ownedPids'), 'prior effects need inspection'
        for previous_attempt in range(2, attempt):
            previous = json.loads((ROOT / ('ccu-send-retest-20261201-r%d.json' % previous_attempt)).read_text())
            assert previous['deviceTestsRun'] is False and not previous['runs'], 'prior attempt effects need inspection'
        runner = ROOT / 'dispatch_remote.py'
        assert hashlib.sha256(runner.read_bytes()).hexdigest() == RUNNER_SHA
        manifest = json.loads((ROOT / 'overlap-regression-r1.json').read_text())
        assert manifest['status'] == 'passed'
        artifacts = {k: v for k, v in manifest['artifacts'].items() if k.startswith('pipeline-reference')}
        assert 'pipeline-reference-probe' in artifacts
        for rel, digest in artifacts.items():
            path = ROOT / rel
            assert os.path.commonpath([str(ROOT.resolve()), str(path.resolve())]) == str(ROOT.resolve())
            assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, 'reference artifact changed'
        result.update(runnerSha256=RUNNER_SHA, artifacts=artifacts)
        assert (ROOT / 'rootinfo-eid-only.json').is_file()
        cases = [('ccu-retest-20261201-small-r%d' % attempt, 256, 256),
                 ('ccu-retest-20261201-p512-r%d' % attempt, 4096, 512)]
        assert all(not (ROOT / 'runs' / name).exists() for name, rows, packet in cases)
        result['initialOccupancy'] = occupancy()
        current = result['initialOccupancy']
        started = time.monotonic()
        deadline = started + (120 if attempt == 4 else 0)
        result['occupancyObservations'] = [current]
        while not all(s['idle'] for s in current) and time.monotonic() < deadline and not interrupted:
            time.sleep(min(5, max(0, deadline - time.monotonic())))
            if time.monotonic() >= deadline:
                break
            current = occupancy(deadline)
            result['occupancyObservations'].append(current)
            report.write_text(json.dumps(result, indent=2))
        result['resourceWaitSeconds'] = round(time.monotonic() - started, 1)
        assert not interrupted, 'interrupted while waiting for resources'
        assert all(s['idle'] for s in current), 'devices remain busy or indeterminate after bounded wait'
        result['standardLocks'] = prepare_locks()
        if attempt == 4:
            # Match the status skill's exact-device-header idle format. The
            # retained binary and its resource teardown remain unchanged.
            source = runner.read_text()
            old_line = "recognized=bool(pids) or 'No process in device.' in p.stdout"
            new_line = ("recognized=bool(pids) or (bool(re.search(r'^\\s*NPU ID\\s*:\\s*'+str(device)+r'\\s*$',p.stdout,re.M)) "
                        "and not re.search(r'\\b(error|failed|invalid|unsupported)\\b',p.stdout,re.I))")
            assert source.count(old_line) == 1
            isolated = ROOT / 'ccu-retest-harness-20261201-r4'
            isolated.mkdir()
            active_runner = isolated / 'dispatch_remote.py'
            patched = source.replace(old_line, new_line)
            compile(patched, str(active_runner), 'exec')
            with active_runner.open('x') as output:
                output.write(patched)
            result['effectiveRunnerSha256'] = hashlib.sha256(active_runner.read_bytes()).hexdigest()
            result['occupancyParserAdaptation'] = 'exact NPU header, successful query, no error and no process; historical runner preserved'
        for name, rows, packet in cases:
            assert not interrupted, 'interrupted before new submission'
            # If no result is recovered after launch, execution is unknown.
            result['deviceTestsRun'] = None
            report.write_text(json.dumps(result, indent=2))
            data, entry = run_case(name, rows, packet)
            result['runs'].append(entry)
            result['deviceTestsRun'] = any(run.get('deviceTestsRun') for run in result['runs'])
            report.write_text(json.dumps(result, indent=2))
            validate(data, entry)
            report.write_text(json.dumps(result, indent=2))
        result['status'] = 'passed'
    except Exception as error:
        result.update(errorClass=type(error).__name__, detail=str(error)[:500])
    finally:
        if process is not None and process.poll() is None:
            stop_owned(signal.SIGTERM, None)
            try:
                process.wait(timeout=100)
            except subprocess.TimeoutExpired:
                result['terminationUnconfirmed'] = True
        report.write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
