"""Build the pinned candidate, launch its mixed-send cases, and validate saved samples."""

from argparse import Namespace
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time

from probe import DEVICES, snapshot


BASE = Path.cwd()
SOURCE = BASE / 'source'
BUILD = BASE / 'build'
REPORT = BASE / 'report.json'
BENCH = SOURCE / 'tests/moonep_combine_ht'
PAYLOAD = 256 * 1024 * 1024
WQE = 64 * 1024
WEIGHTS = (4, 3, 1)
REVISION = 'a6e06416dc6650d2668cb7bcc25cd95ddf420a09'


def write_report(report):
    staged = REPORT.with_suffix('.tmp')
    staged.write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    staged.replace(REPORT)


def run_logged(command, stage, budget):
    with (BASE / f'{stage}.log').open('wb') as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=budget)
    if result.returncode:
        raise RuntimeError(f'{stage} exited {result.returncode}')


def environment(report):
    candidates = (Path('/usr/local/Ascend/cann-9.2.2/set_env.sh'),
                  Path('/usr/local/Ascend/ascend-toolkit/set_env.sh'),
                  Path('/usr/local/Ascend/ascend-toolkit/latest/set_env.sh'))
    setup = next((path for path in candidates if path.is_file()), None)
    if setup is None:
        raise RuntimeError('CANN setup missing')
    process = subprocess.run(['bash', '-c', 'source "$1" >/dev/null 2>&1 && env -0', 'bash', str(setup)],
                             capture_output=True, timeout=30, check=True)
    os.environ.update(dict(item.split('=', 1) for item in os.fsdecode(process.stdout).split('\0') if '=' in item))
    os.environ.pop('ASCEND_RT_VISIBLE_DEVICES', None)
    os.environ['ASCEND_PROCESS_LOG_PATH'] = str(BASE / 'plog')
    driver = Path('/usr/local/Ascend/driver')
    if not (driver / 'lib64/driver').is_dir():
        raise RuntimeError('Ascend driver library directory missing')
    cann = Path(os.environ.get('ASCEND_HOME_PATH') or setup.parent).resolve()
    os.environ['ASCEND_HOME_PATH'] = str(cann)
    sdk = cann / (os.uname().machine + '-linux')
    if not os.access(driver / 'kernel/inc', os.R_OK | os.X_OK) and (sdk / 'include/driver').is_dir():
        shim = BASE / 'driver-shim'
        (shim / 'kernel').mkdir(parents=True)
        (shim / 'lib64').mkdir()
        (shim / 'kernel/inc').symlink_to(sdk / 'include/driver', target_is_directory=True)
        (shim / 'lib64/driver').symlink_to(driver / 'lib64/driver', target_is_directory=True)
        os.environ['ASCEND_DRIVER_PATH'] = str(shim)
    os.environ['LD_LIBRARY_PATH'] = ':'.join(filter(None, (str(driver / 'lib64/driver'),
        str(driver / 'lib64/common'), str(sdk / 'lib64'), os.environ.get('LD_LIBRARY_PATH'))))
    report['cann'] = str(cann)
    driver_version = driver / 'version.info'
    if driver_version.is_file():
        match = re.search(r'(?m)^Version\s*=\s*([\w.-]+)', driver_version.read_text())
        if match:
            report['driver_version'] = match[1]
    listing = subprocess.check_output(['npu-smi', 'info', '-l'], text=True, timeout=16)
    (BASE / 'devices.log').write_text(listing)
    models = sorted(set(re.findall(r'\bAscend950[\w-]*\b', listing)))
    if not models:
        raise RuntimeError('npu-smi did not identify an Ascend950 model')
    report['soc_models'] = models


def rootinfo():
    source = Path(os.environ.get('TILEXR_UDMA_ROOTINFO_PATH', '/etc/hccl_rootinfo.json'))

    def keep_eids(value):
        if isinstance(value, list):
            return [keep_eids(item) for item in value if not (
                isinstance(item, dict) and 'addr' in item and not re.fullmatch('[0-9a-fA-F]{32}', str(item['addr'])))]
        if isinstance(value, dict):
            return {key: keep_eids(item) for key, item in value.items()}
        return value

    original = json.loads(source.read_text())
    filtered = keep_eids(original)
    if len(set(re.findall(r'"addr"\s*:\s*"([0-9a-fA-F]{32})"', json.dumps(filtered)))) < 8:
        raise RuntimeError('UDMA RootInfo has fewer than eight EIDs')
    copy = BASE / 'rootinfo-eid.json'
    copy.write_text(json.dumps(filtered), encoding='utf-8')
    os.environ['TILEXR_UDMA_ROOTINFO_PATH'] = str(copy)


def wait_idle(seconds):
    expires = time.monotonic() + seconds
    with (BASE / 'occupancy.jsonl').open('a', encoding='utf-8') as log:
        while time.monotonic() < expires:
            states = snapshot()
            log.write(json.dumps({'time': int(time.time()), 'devices': states}) + '\n')
            log.flush()
            if states == ['idle'] * len(DEVICES):
                return
            time.sleep(5)
    raise TimeoutError('eight-device wait expired')


def collect(path, rows, rounds, args, mixed):
    expected = {(round_id, rank) for round_id in range(rounds) for rank in DEVICES}
    observed = {(row['round'], row['rank']) for row in rows}
    if len(rows) != len(expected) or observed != expected or any(row['device'] != row['rank'] for row in rows):
        raise RuntimeError('missing or duplicate rank/round samples')
    summary = mixed.mixed_bandwidth(rows, args)
    bandwidth = summary['gbps_per_rank_by_round']
    with (path / 'raw_rounds.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    result = {'min': min(bandwidth), 'max': max(bandwidth), 'mean': statistics.fmean(bandwidth),
              'median': summary['median_gbps_per_rank'], 'rank_samples': len(rows)}
    (path / 'summary.json').write_text(json.dumps({**result, **summary}, indent=2), encoding='utf-8')
    return result


def execute(report, wait_seconds):
    if (BASE / 'revision.txt').read_text().strip() != REVISION:
        raise RuntimeError('revision mismatch')
    environment(report)
    for stage, command, duration in (
        ('configure', ['cmake', '-S', str(SOURCE), '-B', str(BUILD), '-DCMAKE_BUILD_TYPE=Release',
                       '-DTILEXR_BUILD_EP_COMBINE_HT=ON', '-DTILEXR_BUILD_UNITEST=OFF', '-DTILEXR_BUILD_RDMA=OFF',
                       '-DTILEXR_EP_COMBINE_HT_SIM_SEND=OFF', '-DTILEXR_EP_COMBINE_HT_SST_FP32=OFF',
                       '-DTILEXR_ENABLE_PROFILING=ON', '-DBUILD_TESTING=ON'], 180),
        ('build', ['cmake', '--build', str(BUILD), '--target', 'tilexr_combine_ht_test', '--parallel', '8'], 1200),
        ('host_contract', [str(BUILD / 'src/moonep/combine_ht/tilexr_combine_ht_test'), '--mode', 'host'], 60),
    ):
        report['stage'] = stage
        write_report(report)
        run_logged(command, stage, duration)
    binary = BUILD / 'src/moonep/combine_ht/tilexr_combine_ht_test'
    report['binary_sha256'] = hashlib.sha256(binary.read_bytes()).hexdigest()
    report['stage'] = 'rootinfo'
    write_report(report)
    rootinfo()
    sys.path.insert(0, str(BENCH))
    import bench_send as mixed
    from perf_suite.common import benchmark

    # Keep the candidate's rank launch and sample parsing. The occupancy gate also retries indeterminate probes.
    benchmark.wait_idle = lambda _devices, deadline: wait_idle(deadline)
    out = BASE / 'results'
    out.mkdir()
    domain = 209
    defaults = dict(mode='mixed-send', dispatch_ep=8, devices=list(DEVICES), binary=binary, case_timeout=420,
                    domain=domain, weights=WEIGHTS, wqe_bytes=WQE, require_native=True, idle_timeout=wait_seconds,
                    msprof=None)
    cases = [{'case_id': f'mixed-8-{six}-{two}', 'port0': six, 'port1': two, 'wait': 0}
             for six, two in mixed.MIXED_JETTIES]
    if [case['case_id'] for case in cases] != ['mixed-8-8-8', 'mixed-8-16-8', 'mixed-8-16-16']:
        raise RuntimeError('mixed-send matrix mismatch')

    def run(case, phase, *, payload, warmup, rounds, profiling):
        case_id = case['case_id']
        report['stage'] = f'{case_id}/{phase}'
        path = out / case_id / phase
        report['active_case_directory'] = str(path)
        write_report(report)
        path.mkdir(parents=True)
        args = Namespace(**defaults, bytes=payload, warmup=warmup, rounds=rounds, profiling=profiling)
        return collect(path, mixed.run_case(args, case, path, [0]), rounds, args, mixed)

    run(cases[0], 'smoke', payload=8 * 1024 * 1024, warmup=0, rounds=1, profiling='off')
    completed = report['cases']
    for case in cases:
        completed[case['case_id']] = run(case, 'performance', payload=PAYLOAD, warmup=5, rounds=20, profiling='off')
        write_report(report)
    ordered = sorted(cases, key=lambda case: (completed[case['case_id']]['median'], case['case_id']))
    for label, case in zip(('min', 'median', 'max'), ordered):
        result = run(case, 'profile_typical', payload=PAYLOAD, warmup=0, rounds=1, profiling='on')
        completed[case['case_id']]['profile'] = {'representative': label, 'rank_records': result['rank_samples']}
        write_report(report)


def known_errors(report):
    if 'active_case_directory' not in report:
        return []
    patterns = ('RootInfo preparation failed', 'UDMA init failed', 'mixed-send communicator',
                'mixed-send register', 'mixed-send bind Jetty', 'mixed-send kernel', 'mixed-send synchronize',
                'mixed-send SQ/CQ completion', 'mixed-send payload mismatch', 'fullmesh registration unavailable',
                '507035', '507899', 'workspace registration', 'rtKernelLaunchWithFlagV2 failed')
    hits = []
    for path in sorted(Path(report['active_case_directory']).glob('server-0/rank-*.log')):
        text = path.read_text(errors='replace')
        matches = [label for label in patterns if label in text]
        if matches:
            hits.append({'rank': path.stem, 'markers': matches, 'codes': re.findall(
                r'(?i)(?:ret|error|code)\s*[:=]\s*(-?\d+)', text)[-5:]})
    return hits


if __name__ == '__main__':
    report = {'status': 'RUNNING', 'revision': REVISION, 'stage': 'environment', 'devices': list(DEVICES),
              'bytes_per_rank_round': PAYLOAD, 'wqe_bytes': WQE, 'weights': WEIGHTS, 'warmup': 5, 'rounds': 20,
              'cases': {}, 'report_path': str(REPORT)}
    write_report(report)
    try:
        execute(report, int(sys.argv[1]))
    except Exception as error:
        report.update(status='FAIL', error=f'{type(error).__name__}: {error}', known_errors=known_errors(report))
    else:
        report.update(status='PASS', stage='complete')
        report.pop('active_case_directory', None)
    write_report(report)
    print('RESULT_JSON=' + json.dumps(report, ensure_ascii=True), flush=True)
    sys.exit(0 if report['status'] == 'PASS' else 1)
