"""Run clock-aligned full profiling on both hosts and export bounded timing aggregates."""
import concurrent.futures
from decimal import Decimal
import json
import math
import os
import pathlib
import statistics
import subprocess

REVISION = '6863d3b1017e7870a10f69a937488ca13b5481fd'
ROOT = '/root/deepep-ep32-' + REVISION[:12]
HOSTS = ['90.90.93.86', '90.90.93.83']


def run(index, bs, port):
    host = HOSTS[index]
    cfg = {'variant': 'migration', 'root': ROOT,
           'build': ROOT + '/build/experiments/ubx_dispatch',
           'runner': ROOT + '/source/experiments/ubx_dispatch/tests/hardware/run_dispatch_node.py',
           'revision': REVISION, 'index': index, 'coordinator': HOSTS[0], 'bs': bs,
           'label': 'clock-full-bs' + str(bs) + '-01-host' + str(index), 'port': port,
           'nics': ['hrn5_' + str(device // 2) for device in range(16)]}
    config = pathlib.Path('ep32-clock-bs' + str(bs) + '-' + str(index) + '.json')
    config.write_text(json.dumps(cfg), encoding='utf-8')
    entry = pathlib.Path(__file__).with_name('ep32_remote_clock_perf.py')
    for local, remote in [(entry, 'run_clock_perf.py'), (config, 'clock_case.json')]:
        source = pathlib.Path(os.path.relpath(local.resolve(), pathlib.Path.cwd())).as_posix()
        p = subprocess.run(['scp', '-o', 'BatchMode=yes', source,
                            'root@' + host + ':' + ROOT + '/' + remote],
                           capture_output=True, timeout=40)
        assert p.returncode == 0
    script = '''set -e
task_root="$1"
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
export LD_LIBRARY_PATH="$task_root/build/experiments/ubx_dispatch:${LD_LIBRARY_PATH:-}"
export TILEXR_RDMA_GID_INDEX="$2"
exec python3 "$task_root/run_clock_perf.py" "$task_root/clock_case.json"
'''
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                        'root@' + host, 'bash', '-s', '--', ROOT, str([1, 2][index])],
                       input=script.encode(), capture_output=True, timeout=760)
    pathlib.Path('ep32-clock-bs' + str(bs) + '-' + str(index) + '-ssh.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0, 'Inspect saved clock performance evidence on ' + host
    return json.loads(p.stdout.decode().splitlines()[-1])


def stats(values):
    assert values and all(math.isfinite(value) for value in values)
    values = sorted(values)
    def quantile(q):
        at = (len(values) - 1) * q
        low = int(at)
        return values[low] + (values[min(low + 1, len(values) - 1)] - values[low]) * (at - low)
    return {key: round(value, 3) for key, value in {
        'mean_us': statistics.mean(values), 'p50_us': quantile(.5), 'p95_us': quantile(.95),
        'min_us': min(values), 'max_us': max(values), 'stddev_us': statistics.pstdev(values)}.items()}


cases = []
for case_index, bs in enumerate((32, 64, 128)):
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run, index, bs, 23100 + case_index * 600) for index in range(2)]
        hosts = [future.result() for future in futures]
    assert all(host['passed'] for host in hosts) and len({host['route_sha256'] for host in hosts}) == 1
    cores, spans, spreads, events, lags = [], [], [], [], []
    for round_index in range(40):
        rows = sum([host['rounds'][str(round_index)] for host in hosts], [])
        assert sorted(row['rank'] for row in rows) == list(range(32))
        assert len({row['target'] for row in rows}) == 1
        if round_index < 10:
            continue
        starts, ends = [Decimal(row['start']) for row in rows], [Decimal(row['end']) for row in rows]
        cores.append(max(row['core_max_us'] for row in rows))
        spans.append(float((max(ends) - min(starts)) / 1000))
        spreads.append(float((max(starts) - min(starts)) / 1000))
        events.append(max(row['event_us'] for row in rows))
        lags.extend(row['entry_lag_us'] for row in rows)
    cases.append({'bs': bs, 'passed': True, 'ranks': 32, 'warmup': 10, 'measured': 30,
                  'profile_mode': 'full', 'clock_aligned': True, 'core_samples': 32 * 56 * 30,
                  'max_core_duration_per_round': stats(cores), 'aligned_global_span_per_round': stats(spans),
                  'aligned_rank_entry_spread_per_round': stats(spreads),
                  'max_rank_event_duration_per_round': stats(events), 'aligned_rank_entry_lag': stats(lags),
                  'trace_count': sum(len(host['traces']) for host in hosts),
                  'outputs': [host['output'] for host in hosts],
                  'route_sha256': hosts[0]['route_sha256']})
    pathlib.Path('ep32-clock-performance-summary.json').write_text(json.dumps(cases), encoding='utf-8')
print(json.dumps({'revision': REVISION, 'clock_sdk': '3c7195b5fc8bc1584fcb05f891bc32d07e359dff',
                  'passed': True, 'cases': cases, 'timing_scope':
                  'full-profile device cores; excludes calibration, sleep_at and external round barrier; '
                  'global span uses frozen local+bridge clock models'}))
