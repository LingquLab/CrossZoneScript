"""Retained HBM-send fixture; one continuous lock lease, fresh result paths."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import datetime
import fcntl
import hashlib
import ipaddress
import json
import math
import os
import re
import signal
import stat
import statistics
import subprocess
import sys
import time

ROOT = Path('/home/ma-user/work/pr252-b12d6fac/ma-0')
WORK = ROOT / 'send-performance-20261201-r1'
RUNNER_SHA = 'f4b9100253256d2b0de827131b3e7fc5a952ef7d35d460886869f41a7bb5b09c'
locks = []
process = None
interrupted = False
active_rootinfo = ROOT / 'rootinfo-eid-only.json'


def objects(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child)


def check_previous_resource_release():
    previous = ROOT / 'send-performance-20261201-r1' / 'runs/send-perf-smoke'
    data = json.loads((previous / 'result.json').read_text())
    assert data['deviceTestsRun'] and data['exitCodes'] == [1] * 8, 'unexpected previous outcome'
    assert not data.get('forcedExit') and not data.get('incompleteExecution')
    assert not data.get('terminationUnconfirmed') and not data.get('remainingOwnedPids')
    assert all(not Path('/proc', str(pid)).exists() for pid in data['ownedPids']), 'previous owned process still visible'
    assert len(data['postOccupancy']) == 8 and all(
        s['exitCode'] == 0 and s['recognized'] and not s['pids'] for s in data['postOccupancy'])
    proof = []
    for rank in range(8):
        text = (previous / ('rank%d.log' % rank)).read_text(errors='replace')
        contexts = re.findall(r'^dispatch_context_cleanup confirmed=(\d+) original=(-?\d+)$', text, re.M)
        cleanups = re.findall(r'^(?:dispatch_cleanup name=\S+|ccu_send_cleanup rank=\d+ name=\S+|ccu_runtime_cleanup name=\S+) ret=(-?\d+)$', text, re.M)
        exits = re.findall(r'^dispatch_exit rank=' + str(rank) + r' original=(-?\d+) cleanup=(-?\d+) expectedFailure=(\d+)$', text, re.M)
        assert contexts and all(confirmed == '1' for confirmed, original in contexts), 'previous context release unconfirmed'
        assert cleanups and all(int(code) == 0 for code in cleanups), 'previous cleanup API failed'
        assert exits and all(cleanup == '0' for original, cleanup, expected in exits), 'previous final cleanup failed'
        assert 'dispatch_sample ' not in text, 'unexpected previous transmission sample'
        proof.append({'rank': rank, 'contextConfirmed': True, 'cleanupCalls': len(cleanups),
                      'cleanupCallsPassed': True, 'finalCleanupPassed': True, 'samples': 0})
    return proof


def normalize_current_topology():
    source = Path('/etc/hccl_rootinfo.json')
    original = source.read_bytes()
    data = json.loads(original)
    assert isinstance(data, dict) and len(data.get('rank_list', [])) == 8
    topology_path = Path(data['topo_file_path'])
    if not topology_path.is_absolute():
        topology_path = source.parent / topology_path
    topology_bytes = topology_path.read_bytes()
    topology = json.loads(topology_bytes)
    original_rank_list = json.loads(original)['rank_list']
    omitted = 0
    for item in objects(data):
        if 'rank_addr_list' not in item:
            continue
        kept = []
        for entry in item['rank_addr_list']:
            address = str(entry['addr'])
            if re.fullmatch(r'[0-9a-fA-F]{32}', address):
                kept.append(entry)
            elif ipaddress.ip_address(address).version == 4:
                omitted += 1
            else:
                kept.append(entry)
        item['rank_addr_list'] = kept
    counts, ports = [], {}
    for rank in data['rank_list']:
        device = int(rank['device_id'])
        old_rank = next(item for item in original_rank_list if int(item['device_id']) == device)
        before = []
        for entry in objects(old_rank):
            if 'addr' not in entry:
                continue
            address = str(entry['addr'])
            if re.fullmatch(r'[0-9a-fA-F]{32}', address):
                value = bytes.fromhex(address)
            else:
                parsed = ipaddress.ip_address(address)
                if parsed.version == 4:
                    continue
                value = parsed.packed
            before.append((value, [str(port) for port in entry['ports']]))
        after = []
        for entry in objects(rank):
            if 'addr' not in entry:
                continue
            address = str(entry['addr'])
            entry['addr'] = address.lower() if re.fullmatch(r'[0-9a-fA-F]{32}', address) else ipaddress.IPv6Address(address).packed.hex()
            assert re.fullmatch(r'[0-9a-f]{32}', entry['addr']) and isinstance(entry['ports'], list)
            entry['ports'] = [str(port) for port in entry['ports']]
            after.append((bytes.fromhex(entry['addr']), entry['ports']))
        assert before == after and after, 'EID or port loss during private normalization'
        local = int(rank['local_id'])
        assert local not in ports
        ports[local] = {port for value, route_ports in after for port in route_ports}
        counts.append({'device': device, 'localId': local, 'eidCount': len(after)})
    assert {entry['device'] for entry in counts} == set(range(8))
    pairs = set()
    for edge in objects(topology):
        if 'local_a' not in edge or 'local_b' not in edge:
            continue
        a, b = int(edge['local_a']), int(edge['local_b'])
        if a in ports and b in ports and a != b:
            assert {str(p) for p in edge['local_a_ports']} <= ports[a]
            assert {str(p) for p in edge['local_b_ports']} <= ports[b]
            pairs.add(tuple(sorted((a, b))))
    assert len(pairs) == 28, 'current topology does not cover eight-rank fullmesh'
    folder = WORK / 'topology'
    folder.mkdir()
    copied_topology = folder / 'topology.json'
    with copied_topology.open('xb') as output:
        output.write(topology_bytes)
    data['topo_file_path'] = str(copied_topology)
    destination = folder / 'rootinfo-eid-only.json'
    with destination.open('x') as output:
        json.dump(data, output, indent=2)
    assert source.read_bytes() == original and topology_path.read_bytes() == topology_bytes, 'platform configuration changed during snapshot'
    return destination, {'source': str(source), 'sourceSha256': hashlib.sha256(original).hexdigest(),
                         'topologySha256': hashlib.sha256(topology_bytes).hexdigest(),
                         'destination': str(destination), 'devices': counts, 'pairsCovered': len(pairs),
                         'ipv4EntriesOmitted': omitted, 'allEidsAndPortsPreserved': True,
                         'sourceUnchanged': True}


def stop_owned(sig, frame):
    global interrupted
    interrupted = True
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def occupancy():
    def query(device):
        try:
            p = subprocess.run(['npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                               capture_output=True, text=True, timeout=12)
            ids = list(map(int, re.findall(r'Process\s+id\s*:\s*(\d+)', p.stdout, re.I)))
            marker = bool(re.search(r'Process\s+id', p.stdout, re.I))
            header = bool(re.search(r'^\s*NPU ID\s*:\s*' + str(device) + r'\s*$', p.stdout, re.M))
            errors = bool(re.search(r'\b(error|failed|invalid|unsupported)\b', p.stdout, re.I))
            return {'device': device, 'queryExitCode': p.returncode, 'pids': ids,
                    'idle': p.returncode == 0 and header and not marker and not errors}
        except Exception as error:
            return {'device': device, 'idle': False, 'errorClass': type(error).__name__}
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(query, range(8)))


def acquire_locks(paths=None, fault_after=None):
    if paths is None:
        parent = Path('/tmp/shmem-benchmark-npu-locks')
        if not parent.exists():
            parent.mkdir(mode=0o755)
        assert parent.is_dir() and not parent.is_symlink(), 'unsafe lock directory'
        paths = [Path('/tmp/tilexr-ccu-host.lock')] + [parent / ('npu-%d.lock' % i) for i in range(8)]
    records = []
    for path in paths:
        existed = path.exists()
        fd = os.open(str(path), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o666)
        locks.append(fd)
        info = os.fstat(fd)
        assert stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        assert os.stat(str(path), follow_symlinks=False).st_ino == info.st_ino
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        records.append({'path': str(path), 'created': not existed, 'inode': info.st_ino})
        if fault_after == len(records):
            raise RuntimeError('controlled lease initialization failure')
    return records


def release_locks():
    while locks:
        os.close(locks.pop())


def check_lease_cleanup():
    folder = WORK / 'lease-cleanup-checks'
    folder.mkdir()
    paths = [folder / ('test-%d.lock' % i) for i in range(3)]
    passed = []
    for mode in ('normal', 'partial-init', 'interrupted'):
        caught = False
        try:
            acquire_locks(paths, fault_after=2 if mode == 'partial-init' else None)
            if mode == 'interrupted':
                raise InterruptedError('controlled pre-submission interruption')
        except (RuntimeError, InterruptedError):
            caught = True
        finally:
            release_locks()
        assert caught == (mode != 'normal')
        try:
            acquire_locks(paths)
        finally:
            release_locks()
        passed.append(mode)
    try:
        acquire_locks(paths)
        code = 'import sys,json,fcntl,os; fds=json.loads(sys.argv[1]); [(fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB),os.close(fd)) for fd in fds]'
        inherited = subprocess.run(['bash', '-c', 'exec python3 -c "$1" "$2"',
                                    'lease-check', code, json.dumps(locks)],
                                   pass_fds=tuple(locks), capture_output=True, timeout=10)
        assert inherited.returncode == 0, 'inherited lease descriptor check failed'
        competing = os.open(str(paths[0]), os.O_RDONLY | os.O_NOFOLLOW)
        try:
            blocked = False
            try:
                fcntl.flock(competing, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                blocked = True
            assert blocked, 'parent lease unexpectedly released by child'
        finally:
            os.close(competing)
    finally:
        release_locks()
    passed.append('inherited-descriptor')
    return passed


def adapt_runner(source):
    old = "    for path in ['/tmp/tilexr-ccu-host.lock']+['/tmp/shmem-benchmark-npu-locks/npu-%d.lock'%i for i in range(8)]:\n        fd=os.open(path,os.O_RDWR);fds.append(fd);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)"
    new = "    for inherited_fd in json.loads(os.environ['CCU_RETEST_LEASE_FDS']):\n        fd=os.dup(inherited_fd);fds.append(fd);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)"
    assert source.count(old) == 1, 'unexpected lock acquisition code'
    source = source.replace(old, new)
    old_idle = "recognized=bool(pids) or 'No process in device.' in p.stdout"
    new_idle = ("recognized=bool(pids) or (bool(re.search(r'^\\s*NPU ID\\s*:\\s*'+str(device)+r'\\s*$',p.stdout,re.M)) "
                "and not re.search(r'Process\\s+id|\\b(error|failed|invalid|unsupported)\\b',p.stdout,re.I))")
    assert source.count(old_idle) == 1
    source = source.replace(old_idle, new_idle)
    old_work = "work=ROOT/'runs'/name;work.mkdir(parents=True,exist_ok=False)"
    new_work = "work=Path(os.environ['CCU_RETEST_OUTPUT'])/'runs'/name;work.mkdir(parents=True,exist_ok=False)"
    assert source.count(old_work) == 1
    source = source.replace(old_work, new_work)
    compile(source, 'isolated-retained-runner', 'exec')
    return source


def stats(values):
    assert values and all(math.isfinite(value) and value >= 0 for value in values)
    return {'median': statistics.median(values), 'min': min(values), 'max': max(values)}


def run_case(name, transport, rows, packet, count):
    global process
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('PR252_', 'MOONEP_CCU_', 'TILEXR_', 'ASCEND_PROCESS_LOG_')) and k != 'LD_PRELOAD'}
    env.update(PR252_ROOTINFO_PATH=str(active_rootinfo), PR252_PACKET_TOKENS=str(packet),
               CCU_RETEST_LEASE_FDS=json.dumps(locks), CCU_RETEST_OUTPUT=str(WORK))
    command = ['bash', '-c',
               'source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 && exec python3 "$@"',
               'send-performance', str(WORK / 'dispatch_remote.py'), name,
               'pipeline-reference', transport, str(rows), str(count)]
    with (WORK / (name + '.stdout')).open('x') as out, (WORK / (name + '.stderr')).open('x') as err:
        process = subprocess.Popen(command, env=env, stdout=out, stderr=err,
                                   start_new_session=True, pass_fds=tuple(locks))
        try:
            code = process.wait(timeout=700)
        except subprocess.TimeoutExpired:
            stop_owned(signal.SIGTERM, None)
            process.wait(timeout=100)
            raise RuntimeError('case deadline reached; inspect cleanup before another submission')
    result = json.loads((WORK / 'runs' / name / 'result.json').read_text())
    entry = {key: result[key] for key in ('case', 'deviceTestsRun', 'cleanupConfirmed', 'exitCodes',
                                        'rankChecks', 'errorClass', 'detail', 'remainingOwnedPids') if key in result}
    entry.update(exitCode=code, transport=transport, rows=rows, packetTokens=packet,
                 savedResult=str(WORK / 'runs' / name / 'result.json'))
    return result, entry


def validate(result, entry, count):
    assert entry['exitCode'] == 0 and result.get('cleanupConfirmed'), 'case failed or cleanup unconfirmed'
    assert result.get('deviceTestsRun') and result['exitCodes'] == [0] * 8
    checks = result.get('rankChecks', [])
    assert len(checks) == 8 and all(c['payloadGuardStatusPassed'] and c['exitMarkerPassed'] and
                                    c['cleanupCallsPassed'] and c['ccuContextCleanupPassed'] for c in checks)
    samples = json.loads((Path(entry['savedResult']).parent / 'samples.json').read_text())
    assert len(samples) == 8 * count
    assert {(s['rank'], s['epoch']) for s in samples} == {(r, e) for r in range(8) for e in range(1, count + 1)}
    for sample in samples:
        assert not any(sample[key] for key in ('bad', 'guardBad', 'status', 'kernelStatus'))
        assert all(sample['tx%d' % peer] == (0 if peer == sample['rank'] else entry['rows'] * 7168)
                   for peer in range(8)), 'remote TX count mismatch'
    configs = result['configurationRows']
    assert configs
    config = dict(re.findall(r'(\w+)=(\S+)', configs[0]))
    assert all(config[k] == str(v) for k, v in {'ranks': 8, 'peers': 7, 'pairs': 28, 'directions': 56,
                                               'bidirectional': 1, 'inputBytes': 7168, 'workers': 8,
                                               'rows': entry['rows'], 'phaseTrace': 0,
                                               'mixedRoutes': 0, 'shuffledRoutes': 0}.items())
    assert config['eventScope'] == 'after_arm_before_dispatch_launch'
    assert config['localCopy'] == config['outputCopy'] == 'original'
    expected_payload = entry['packetTokens'] * 7168 if entry['transport'] == 'ccu' else 7168
    assert config['payloadBytes'] == str(expected_payload)
    assert config['dataLoopsPerPeer'] == ('1' if entry['transport'] == 'ccu' else '0')
    assert all(config[key] == '0' for key in ('controlLoops', 'forwardLoops', 'activeMs', 'touchedMs',
                                             'plannedMs', 'bankPerDataLoop', 'activeBanks', 'touchedBanks'))
    entry.update(remoteTxVerified=True, configuration=config)
    return [sample for sample in samples if sample['epoch'] > 1]


def summarize(retained):
    summaries = {}
    for key in ('udma', 'ccu256', 'ccu512'):
        samples = [s for run in retained if run['key'] == key for s in run['formalSamples']]
        ranks = []
        for rank in range(8):
            rows = [s for s in samples if s['rank'] == rank]
            assert len(rows) == 10
            row = {'rank': rank, 'formalSamples': len(rows)}
            for field in ('eventUs', 'armHostUs', 'remoteTicks', 'stageTicks', 'routePrepareTicks',
                          'publishTicks', 'ccuWaitTicks', 'finalDrainTicks'):
                if field in rows[0]:
                    row[field] = stats([s[field] for s in rows])
            assert row['eventUs']['min'] > 0
            row['effectiveGBpsPerPeerAverage'] = stats([4096 * 7168 / s['eventUs'] / 1000 for s in rows])
            if key != 'udma':
                row['commonTicks'] = stats([s['ccuCommonEndTicks'] - s['ccuWorkBeginTicks'] for s in rows])
            ranks.append(row)
        summaries[key] = ranks
    return summaries


def main():
    global WORK, active_rootinfo
    run = sys.argv[1]
    assert run in ('20261201-r1', '20261201-r2')
    WORK = ROOT / ('send-performance-' + run)
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop_owned)
    WORK.mkdir(exist_ok=False)
    report = WORK / 'result.json'
    result = {'host': 'ma-0', 'status': 'running', 'stage': 'provenance', 'deviceTestsRun': False,
              'sessionId': '48a28e04-fc46-404f-8aae-48d079c3eeb6', 'leaseOwnerPid': os.getpid(),
              'hostname': os.uname().nodename,
              'bootId': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
              'timeUtc': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'runs': [],
              'savedResult': str(report), 'runtimeRevision': '5b333d56b6815f636fceaf8dc74f859c39040338',
              'probeRevision': 'e3c10684250afc8e53fc4ec235b200ed83e7dabe',
              'timing': 'rank-local ACL event after Arm before Dispatch launch through completion; original copies included; Arm host separate; not public end-to-end',
              'bandwidthDefinition': 'single-direction effective TX rank average per peer = 29360128/eventUs/1000 GB/s; not separately timed links',
              'shape': {'rowsPerRank': 4096, 'topK': 8, 'hiddenSize': 3584, 'inputBytesPerToken': 7168,
                        'ranks': 8, 'peersPerRank': 7, 'pairs': 28, 'directions': 56, 'bidirectional': True,
                        'aivPerRank': 8, 'effectiveTxBytesPerDirection': 29360128},
              'warmupPerLeg': 1, 'formalPerLeg': 5, 'formalPerConfigurationPerRank': 10,
              'tickFrequencyHz': None, 'retainedRuns': []}
    report.write_text(json.dumps(result, indent=2))
    try:
        if run == '20261201-r2':
            result['previousNativeReleaseEvidence'] = check_previous_resource_release()
        for attempt in (1, 2, 3, 4):
            previous = json.loads((ROOT / ('ccu-send-retest-20261201-r%d.json' % attempt)).read_text())
            assert previous['deviceTestsRun'] is False, 'prior device effects need inspection'
        runner = ROOT / 'dispatch_remote.py'
        assert hashlib.sha256(runner.read_bytes()).hexdigest() == RUNNER_SHA, 'retained runner changed'
        manifest = json.loads((ROOT / 'overlap-regression-r1.json').read_text())
        assert manifest['status'] == 'passed'
        artifacts = {rel: sha for rel, sha in manifest['artifacts'].items() if rel.startswith('pipeline-reference')}
        assert 'pipeline-reference-probe' in artifacts
        for rel, sha in artifacts.items():
            path = ROOT / rel
            assert os.path.commonpath([str(ROOT.resolve()), str(path.resolve())]) == str(ROOT.resolve())
            assert hashlib.sha256(path.read_bytes()).hexdigest() == sha, 'artifact changed: ' + rel
        rootinfo = ROOT / 'rootinfo-eid-only.json'
        result.update(artifacts=artifacts, historicalRunnerSha256=RUNNER_SHA,
                      rootinfoSha256=hashlib.sha256(rootinfo.read_bytes()).hexdigest())
        if run == '20261201-r2':
            active_rootinfo, result['privateTopologySnapshot'] = normalize_current_topology()
            result['rootinfoSha256'] = hashlib.sha256(active_rootinfo.read_bytes()).hexdigest()
        result['versionMetadata'] = {}
        for filename in ('/usr/local/Ascend/ascend-toolkit/latest/version.cfg',
                         '/usr/local/Ascend/ascend-toolkit/latest/aarch64-linux/ascend_toolkit_install.info',
                         '/usr/local/Ascend/driver/version.info'):
            path = Path(filename)
            if path.is_file():
                fields = {}
                for line in path.read_text(errors='replace').splitlines():
                    match = re.match(r'^\s*([A-Za-z_]*[Vv]ersion[A-Za-z_]*)\s*=\s*([A-Za-z0-9_.+\-]+)\s*$', line)
                    if match:
                        fields[match.group(1)] = match.group(2)
                if fields:
                    result['versionMetadata'][filename] = fields
        patched = adapt_runner(runner.read_text())
        with (WORK / 'dispatch_remote.py').open('x') as output:
            output.write(patched)
        result['effectiveRunnerSha256'] = hashlib.sha256(patched.encode()).hexdigest()
        result['harnessChanges'] = ['strict empty-query parser', 'inherited continuous advisory lock lease', 'new output directory']
        result['leaseCleanupChecks'] = check_lease_cleanup()
        result['stage'] = 'resource-check'
        result['lockLease'] = acquire_locks()
        result['initialOccupancy'] = occupancy()
        assert all(s['idle'] for s in result['initialOccupancy']), 'devices busy or indeterminate; no launch'
        # No resource gap between smoke and formal legs for lock-cooperating jobs.
        cases = [('smoke', 'ccu', 256, 256, 2),
                 ('urma-a', 'udma', 4096, 512, 6), ('p256-a', 'ccu', 4096, 256, 6),
                 ('p512-a', 'ccu', 4096, 512, 6), ('p512-b', 'ccu', 4096, 512, 6),
                 ('p256-b', 'ccu', 4096, 256, 6), ('urma-b', 'udma', 4096, 512, 6)]
        for label, transport, rows, packet, count in cases:
            assert not interrupted, 'interrupted before next submission'
            result.update(stage=label, deviceTestsRun=None)
            report.write_text(json.dumps(result, indent=2))
            data, entry = run_case('send-perf-' + label, transport, rows, packet, count)
            result['runs'].append(entry)
            result['deviceTestsRun'] = any(run.get('deviceTestsRun') for run in result['runs'])
            report.write_text(json.dumps(result, indent=2))
            formal = validate(data, entry, count)
            if label != 'smoke':
                key = 'udma' if transport == 'udma' else 'ccu%d' % packet
                result['retainedRuns'].append({'case': entry['case'], 'key': key, 'formalSamples': formal})
            report.write_text(json.dumps(result, indent=2))
        result['summaries'] = summarize(result['retainedRuns'])
        historical = json.loads((ROOT / 'packet-performance-r1-batch2.json').read_text())
        final = json.loads((ROOT / 'pipeline-final-p512-r1.json').read_text())
        assert historical['status'] == final['status'] == 'passed'
        result['historicalRank0'] = {'ccu256': historical['summaries']['packet256'][0],
                                    'ccu512': historical['summaries']['packet512'][0],
                                    'finalCcu512': final['summaries']['ccu'][0],
                                    'finalUrma': final['summaries']['udma'][0]}
        result['stage'] = 'complete'
        result['status'] = 'passed'
    except Exception as error:
        result.update(status='failed', errorClass=type(error).__name__, detail=str(error)[:700])
    finally:
        if process is not None and process.poll() is None:
            stop_owned(signal.SIGTERM, None)
            try:
                process.wait(timeout=100)
            except subprocess.TimeoutExpired:
                result['terminationUnconfirmed'] = True
        release_locks()
        result['lockLeaseReleased'] = True
        result['completedAtUtc'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        size = subprocess.run(['du', '-s', '-B1', str(WORK)], capture_output=True, text=True, timeout=15)
        if size.returncode == 0:
            result['experimentAllocatedBytes'] = int(size.stdout.split()[0])
        disk = os.statvfs(str(WORK))
        result['filesystemAvailableBytes'] = disk.f_bavail * disk.f_frsize
        report.write_text(json.dumps(result, indent=2))
    export = {k: v for k, v in result.items() if k not in ('retainedRuns', 'artifacts', 'lockLease')}
    print(json.dumps(export))
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
