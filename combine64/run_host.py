# Copyright (c) 2026 TileXR Project.
"""Prepare and run one Combine-HT SST case on the task-owned container."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import time

SESSION = '04b8bc2f-2c41-4b7e-b8a4-16ea70621bfb'
REVISIONS = {'46979feb': '46979feb87abe2e412684bb86dc20ab5bb052ba5',
             'd4cab652': 'd4cab6525722271a53044f29a598b2a251525a98',
             '286ea416': '286ea4169367801ca3b77baa878cb066374a2a60'}
SESSION_ROOT = Path(f'/mnt/share/tilexr-sim-jobs/{SESSION}')
TEMPLATE = Path('/mnt/share/tilexr-sim-jobs/b4f4660a-6144-453c-99f7-339b40f56c54/inter-server-native/t4-sst-mte-bulk-forward-hotpath-1a2f3549')
IMAGE = 'sha256:19e063d4eebab9785ad24b175ee1567dfb24c1180698f67fe0ab32a731a19cd5'
PLATFORM_FILES = {'test_UBusSim.py', 'sst-environment.json', 'environment.snapshot.json', 'installed_model.py'}

def json_file(path):
    return json.loads(path.read_text())


def digest(path):
    with path.open('rb') as stream:
        value = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
        return value.hexdigest()


def task_container(root, revision):
    identity = json_file(root / 'identity.json')
    assert identity['revision'] == revision and identity['image'] == IMAGE
    cid = identity['container_id']
    info = json.loads(subprocess.check_output(['docker', 'inspect', cid], timeout=20))[0]
    assert info['Id'] == cid and info['Image'] == IMAGE
    assert info['HostConfig']['NetworkMode'] == 'none'
    assert info['Config']['Labels']['crosszone.session'] == SESSION
    assert info['State']['Running']
    mounts = {m['Destination']: m for m in info['Mounts']}
    assert mounts['/work']['Source'] == str(root)
    assert mounts['/work/source']['Source'] == str(root / 'source')
    assert mounts['/work/source']['RW'] is False
    return cid


def stage_tools(root, files):
    key = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()[:16]
    tools = root / 'tools' / key
    tools.mkdir(parents=True, exist_ok=True)
    assert files.keys() == {'fixture.py', 'prefill.cpp', 'sim_case.py', 'return_case.py', 'addressed_exports.py'}
    for name, content in files.items():
        path = tools / name
        if path.exists():
            assert path.read_bytes() == content.encode()
        else:
            path.write_bytes(content.encode())
    platform = root / 'platform'
    platform.mkdir(exist_ok=True)
    assert json_file(TEMPLATE / 'run.json')['status'] == 'sst_and_checker_passed'
    pinned = json_file(TEMPLATE / 'case-manifest.json')['files']
    selected = {}
    for name, expected in pinned.items():
        relative = PurePosixPath(name)
        assert not relative.is_absolute() and '..' not in relative.parts
        if name not in PLATFORM_FILES and relative.parts[0] not in {'v310_config', 'UBusSim_config'}:
            continue
        if name == 'v310_config/workload_config.yml':
            continue
        assert digest(TEMPLATE / name) == expected, name
        path = platform / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            shutil.copyfile(TEMPLATE / name, path)
        assert digest(path) == expected, name
        selected[name] = expected
    assert PLATFORM_FILES <= selected.keys(), 'platform_files_missing'
    assert all(any(name.startswith(prefix + '/') for name in selected)
               for prefix in ('v310_config', 'UBusSim_config'))
    return tools, selected



def summary(root, case):
    path = root / 'cases' / case / 'phase-result.json'
    if path.is_file():
        result = json_file(path)
        return {key: result[key] for key in (
            'candidate_commit', 'stage', 'tokens', 'status', 'world', 'hidden', 'topk', 'experts',
            'blocks', 'port_jetties', 'routes_sha256', 'source_object_sha256', 'kernel_sha256',
            'model_config', 'checked_ranks', 'checked_bytes', 'guards',
            'sst_threads', 'local_return_qp_base', 'chunk_tokens', 'chunks',
            'stop_at_us', 'diagnostic_only', 'ready_markers', 'joint_status',
            'gather_done', 'outstanding_sq', 'outstanding_sq_examples', 'probe_missing_ranks',
            'platform_simulated_us', 'sst_wall_seconds', 'runner_wall_seconds',
            'returncode', 'error') if key in result}
    progress = root / 'progress.json'
    return {'status': 'report_pending', 'progress': json_file(progress) if progress.is_file() else None}


def case_activity(root, case, revision):
    directory = root / 'cases' / case
    run_path = directory / 'run.json'
    report = {}
    if run_path.is_file():
        run = json_file(run_path)
        report.update({key: run[key] for key in ('status', 'returncode', 'sst_wall_seconds') if key in run})
        report['elapsed_seconds'] = round(time.time() - run['started_unix'], 1)
        if run['status'] == 'running' and run.get('returncode') is None:
            container = task_container(root, revision)
            process = subprocess.run(['docker', 'exec', container, 'cat', f"/proc/{run['pid']}/stat"],
                                     capture_output=True, timeout=10)
            if process.returncode == 0:
                fields = process.stdout.decode().rsplit(')', 1)[1].split()
                report.update(process_state=fields[0], cpu_ticks=int(fields[11]) + int(fields[12]))
    log = directory / 'sim.log'
    if log.is_file():
        info = log.stat()
        with log.open('rb') as stream:
            stream.seek(max(0, info.st_size - 524288))
            tail = stream.read().decode(errors='replace')
        cq = re.findall(r'Sim: ([0-9]+)[(]cycle[)][^\n]*WrCQEResp', tail)
        complete = re.search(r'Simulation is complete, simulated time: ([0-9.]+) (ns|us|ms|s)', tail)
        low_address = re.findall(r'Unknown low level mem to access!\[addr=\s*([0-9]+)\]', tail)
        report.update(sim_log_bytes=info.st_size, sim_log_mtime_unix=info.st_mtime,
                      last_cq_cycle=int(cq[-1]) if cq else None,
                      completion=list(complete.groups()) if complete else None,
                      lsu_low_address=int(low_address[-1]) if low_address else None)
        if report.get('returncode') == 255:
            lines = [line.strip() for line in tail.splitlines()
                     if re.search(r'\b(?:fatal|error|assert(?:ion)?)\b', line, re.IGNORECASE)]
            report['fatal_diagnostic'] = [re.sub(r'[^ -~]', '?', line)[:280] for line in lines[-5:]]
    return report


LIVE_PROBE = r'''
import json
import os
from pathlib import Path
import re
import signal
import sys
import time

case = Path(sys.argv[1])
components = sys.argv[2] == 'components'
signal_number = signal.SIGUSR2 if components else signal.SIGUSR1
run = json.loads((case / 'run.json').read_text())
pid = run['pid']
proc = Path('/proc') / str(pid)
log = case / 'sim.log'
report = {'run_status': run['status']}

def proc_fields(name):
    return dict(line.split(':', 1) for line in (proc / name).read_text().splitlines() if ':' in line)

try:
    argv = (proc / 'cmdline').read_bytes().decode().split(chr(0))
    status = proc_fields('status')
    assert run['status'] == 'running' and run.get('returncode') is None
    assert status['Name'].strip() == 'sstsim.x' and str(case / 'test_UBusSim.py') in argv
    flag = 'sigusr2' if components else 'sigusr1'
    bare_signal = not any(arg.startswith(('--' + flag, '--disable-signal-handlers')) for arg in argv)
    default_action = bare_signal and flag not in (case / 'test_UBusSim.py').read_text().lower()
    installed = bool(int(status['SigCgt'], 16) & (1 << (signal_number - 1)))
    report.update(threads=int(status['Threads']), rss_kib=int(status['VmRSS'].split()[0]),
                  status_signal_enabled=installed and default_action)
    report['samples'] = []
    for _ in range(1 if components else 2):
        offset = log.stat().st_size
        if installed and default_action:
            os.kill(pid, signal_number)
        time.sleep(9)
        with log.open('rb') as stream:
            stream.seek(offset)
            suffix = stream.read(2 * 1024 * 1024 if components else 65536).decode(errors='replace')
        cycles = [int(t) for t in re.findall(r'CurrentSimCycle[^0-9\n]*([0-9]+)', suffix)]
        io = proc_fields('io')
        files = [entry.stat() for entry in (case / 'bin').glob('david_*.bin')]
        report['samples'].append({'cycles': sorted(set(cycles)), 'cycle_reports': len(cycles),
                                  'wchar': int(io['wchar']), 'dump_files': len(files),
                                  'dump_bytes': sum(entry.st_size for entry in files)})
        if components:
            pc = re.findall(r'(?i)\b(?:pc|program counter)\s*[:=]\s*(0x[0-9a-f]+|[0-9]+)', suffix)
            report['component_report_bytes'] = log.stat().st_size - offset
            report['pc_reports'] = len(pc)
            report['pc_samples'] = sorted(set(pc))[:16]
            report['component_labels'] = {label: suffix.lower().count(label)
                                          for label in ('aicore', 'aiv', 'lsul1', 'pending', 'program counter')}
except (FileNotFoundError, ProcessLookupError):
    report['observed_process_exit'] = True
print(json.dumps(report, separators=(',', ':')))
'''


STOP_STALLED = r'''
import json
import os
from pathlib import Path
import re
import signal
import sys

case = Path(sys.argv[1])
expected_cq = int(sys.argv[2])
record = json.loads((case / 'run.json').read_text())
result = {'stopped': False}
log = case / 'sim.log'
try:
    with log.open('rb') as stream:
        stream.seek(max(0, log.stat().st_size - 524288))
        tail = stream.read().decode(errors='replace')
    last_cq = re.findall(r'Sim: ([0-9]+)[(]cycle[)][^\n]*WrCQEResp', tail)
    if record['status'] == 'running' and record.get('returncode') is None and last_cq and int(last_cq[-1]) == expected_cq:
        process = Path('/proc') / str(record['pid'])
        cmdline = (process / 'cmdline').read_bytes().decode().rstrip(chr(0)).split(chr(0))
        assert (process / 'comm').read_text().strip() == 'sstsim.x'
        assert str(case / 'test_UBusSim.py') in cmdline
        parent = int((process / 'stat').read_text().rsplit(')', 1)[1].split()[1])
        controller = (Path('/proc') / str(parent) / 'cmdline').read_bytes().decode().rstrip(chr(0)).split(chr(0))
        config = json.loads(controller[-1])
        assert Path(controller[0]).name == 'python3' and Path(controller[1]).name == 'sim_case.py'
        assert (config['action'], config['tokens'], config['attempt'], config['revision']) == (
            record['stage'], record['tokens'], record['attempt'], record['candidate_commit'])
        os.kill(parent, signal.SIGTERM)
        result['stopped'] = True
except (FileNotFoundError, ProcessLookupError):
    result['observed_exit'] = True
print(json.dumps(result))
'''


def main(request):
    host = subprocess.check_output(['hostname', '-s'], timeout=10).decode().strip()
    candidate = request['candidate']
    revision = REVISIONS[candidate]
    assert host == 'host-94-26' and request['revision'] == revision
    bs, attempt = request['bs'], request['attempt']
    assert bs in (4, 16, 32, 128) and isinstance(attempt, int) and 1 <= attempt <= 10
    root = SESSION_ROOT / f'run-{candidate}-a1'
    case = f't{bs}-joint-final-a{attempt}'
    log_dir = root / 'logs'
    if request['action'] == 'stop-stalled':
        known_stalls = {1: 1764271000, 3: 1764271000, 4: 1766032000, 5: 2059378000}
        assert candidate == '46979feb' and bs == 128
        assert request['last_cq_cycle'] == known_stalls[attempt]
        cid = task_container(root, revision)
        stopped = subprocess.check_output(
            ['docker', 'exec', cid, 'python3', '-c', STOP_STALLED, f'/work/cases/{case}',
             str(request['last_cq_cycle'])], timeout=20)
        report = json.loads(stopped)
        terminal = root / 'cases' / case / 'phase-result.json'
        deadline = time.monotonic() + 45
        while report['stopped'] and not terminal.is_file() and time.monotonic() < deadline:
            time.sleep(1)
        report['summary'] = summary(root, case)
        report['activity'] = case_activity(root, case, revision)
        print(json.dumps(report, separators=(',', ':')))
        return 0
    if request['action'] == 'status':
        wait_seconds = request.get('wait_seconds', 0)
        assert type(wait_seconds) is int and 0 <= wait_seconds <= 900
        deadline = time.monotonic() + wait_seconds
        terminal = root / 'cases' / case / 'phase-result.json'
        while not terminal.is_file():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(20, remaining))
        report = summary(root, case)
        report['activity'] = case_activity(root, case, revision)
        if request.get('snapshot_evidence'):
            assert report['status'] == 'diagnostic_snapshot'
            cid = task_container(root, revision)
            code = request['decoder_source'] + '\n' + request['snapshot_evidence']
            code = code.replace('if __name__ == "__main__":', 'if False:', 1)
            result = subprocess.check_output(
                ['docker', 'exec', cid, 'python3', '-c', code, f'/work/cases/{case}'],
                timeout=30)
            report['snapshot_evidence'] = json.loads(result)
        if request.get('live_probe') and report['activity'].get('process_state'):
            cid = task_container(root, revision)
            result = subprocess.run(
                ['docker', 'exec', cid, 'python3', '-c', LIVE_PROBE, f'/work/cases/{case}',
                 'components' if request.get('component_status') else 'core'],
                capture_output=True, timeout=30)
            report['live_probe'] = json.loads(result.stdout) if result.returncode == 0 else {'probe_exit': result.returncode}
        report['host_resources'] = {'logical_cpus': len(os.sched_getaffinity(0)),
                                    'load_5min': round(os.getloadavg()[1], 1),
                                    'share_free_gib': round(shutil.disk_usage(SESSION_ROOT).free / 2**30, 1)}
        log = log_dir / f'{case}.log'
        if log.is_file():
            report['runner_log_bytes'] = log.stat().st_size
        print(json.dumps(report, separators=(',', ':')))
        return 0
    assert request['action'] in ('run', 'snapshot')
    seconds = request['timeout']
    assert isinstance(seconds, int) and 120 <= seconds <= 14400
    threads = request['sst_threads']
    assert threads in (8, 16)
    cid = task_container(root, revision)
    if threads == 16:
        assert len(os.sched_getaffinity(0)) >= threads
        subprocess.run(['docker', 'update', '--cpus', str(threads), cid],
                       check=True, capture_output=True, timeout=30)
        quota = subprocess.check_output(
            ['docker', 'inspect', '--format', '{{.HostConfig.NanoCpus}}', cid],
            timeout=20)
        assert int(quota) == threads * 10**9
    tools, platform = stage_tools(root, request['files'])
    config = {'action': 'joint-final', 'tokens': bs, 'attempt': attempt, 'timeout': seconds,
              'revision': revision, 'platform_sha256': platform, 'sst_threads': threads,
              'intra_cores': 8, 'peer_slots': 1}
    return_qp_base = request.get('return_qp_base', 0)
    assert type(return_qp_base) is int and return_qp_base in (0, 8)
    if return_qp_base:
        config['return_qp_base'] = return_qp_base
    chunk_tokens = request.get('chunk_tokens')
    if chunk_tokens is not None:
        assert type(chunk_tokens) is int and 0 < chunk_tokens <= bs and bs % chunk_tokens == 0
        if (candidate, bs, attempt) == ('46979feb', 128, 5):
            previous = root / 'cases/t128-joint-final-a4/phase-result.json'
            deadline = time.monotonic() + 180
            while not previous.is_file() and time.monotonic() < deadline:
                time.sleep(2)
            prior = json_file(previous)
            assert prior['status'] in ('interrupted', 'timed_out', 'failed')
            assert prior['candidate_commit'] == revision and prior['local_return_qp_base'] == 8
        config['chunk_tokens'] = chunk_tokens
    if request['action'] == 'snapshot':
        assert bs == 128 and attempt > 1 and 1800 <= request['stop_at_us'] <= 2100
        config['snapshot_from'] = 't128-joint-final-a1'
        config['diagnostic_stop_us'] = request['stop_at_us']
    entry = '/work/' + str(tools.relative_to(root) / 'sim_case.py')
    overhead = 1500 if bs == 128 else 600
    with (log_dir / f'{case}.log').open('xb') as log:
        command = ['docker', 'exec', cid, 'timeout', '--kill-after=25', str(seconds + overhead),
                   'python3', entry, json.dumps(config, separators=(',', ':'))]
        proc = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=seconds + overhead + 40)
    report = summary(root, case)
    print(json.dumps(report, separators=(',', ':')))
    expected = 'diagnostic_snapshot' if request['action'] == 'snapshot' else 'sst_and_checker_passed'
    return proc.returncode or (0 if report['status'] == expected else 1)
