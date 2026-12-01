"""Restore absent advisory lock files, then run two retained CCU send cases."""
from pathlib import Path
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

ROOT = Path('/home/ma-user/work/pr252-b12d6fac/ma-0')
RUNNER_SHA = 'f4b9100253256d2b0de827131b3e7fc5a952ef7d35d460886869f41a7bb5b09c'
process = None
interrupted = False


def stop_owned(sig, frame):
    global interrupted
    interrupted = True
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def occupancy():
    states = []
    for device in range(8):
        query = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                               capture_output=True, text=True, timeout=15)
        pids = re.findall(r'Process id\s*:\s*(\d+)', query.stdout)
        states.append({'device': device, 'exitCode': query.returncode,
                       'idle': query.returncode == 0 and not pids and
                               'No process in device.' in query.stdout,
                       'processCount': len(pids)})
    return states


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
               'ccu-retest', str(ROOT / 'dispatch_remote.py'), name,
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
    args = json.loads(base64.b64decode(sys.argv[1]))
    assert args in ({'attempt': 2}, {'attempt': 3})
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
        if attempt == 3:
            previous = json.loads((ROOT / 'ccu-send-retest-20261201-r2.json').read_text())
            assert previous['deviceTestsRun'] is False and not previous['runs'], 'second attempt effects need inspection'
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
        assert all(s['idle'] for s in result['initialOccupancy']), 'devices busy or indeterminate'
        result['standardLocks'] = prepare_locks()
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
