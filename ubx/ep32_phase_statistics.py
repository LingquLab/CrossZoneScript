"""Collect only aggregate timings from existing 30-round evidence; no NPU launch."""
import concurrent.futures
import json
import pathlib
import statistics
import subprocess
from collections import defaultdict

from ssh_login import is_selected_green, ssh_options

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
source = pathlib.Path(__file__).with_name('ep32_remote_phase_statistics.py').read_bytes()
hosts = ['90.90.93.86', '90.90.93.83']


def read(index):
    p = subprocess.run(['ssh', *ssh_options(), 'root@'+hosts[index], 'python3', '-', str(index)],
                       input=source, capture_output=True, timeout=300)
    pathlib.Path('ep32-phase-statistics-host'+str(index)+'.log').write_bytes(p.stdout+p.stderr)
    assert p.returncode == 0, 'Inspect saved phase statistics log for host '+str(index)
    return json.loads(p.stdout)


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    data = list(pool.map(read, range(2)))
report = {}
for bs in ('32', '64', '128'):
    report[bs] = {}
    routes = set()
    for label in ('old', 'new'):
        samples = defaultdict(lambda: defaultdict(lambda: {'n': 0, 'sum': 0., 'max': 0.}))
        for host in data:
            case = host[label][bs]
            routes.add(case['route_sha256'])
            for name, rounds in case['phases'].items():
                for r, values in rounds.items():
                    aggregate = samples[name][int(r)]
                    aggregate['n'] += values['n']
                    aggregate['sum'] += values['sum']
                    aggregate['max'] = max(aggregate['max'], values['max'])
        phases = {}
        for name, by_round in samples.items():
            assert set(by_round) == set(range(10, 40))
            count = sum(group['n'] for group in by_round.values())
            means = [group['sum']/group['n'] for group in by_round.values()]
            phases[name] = {'n': count, 'mean': sum(group['sum'] for group in by_round.values())/count,
                            'round_mean_stddev': statistics.pstdev(means),
                            'round_max_mean': statistics.mean(group['max'] for group in by_round.values())}
        report[bs][label] = phases
    assert len(routes) == 1
last = json.loads(pathlib.Path('ep32-clock-phase-comparison.json').read_text())
report['last_round_trace'] = last
pathlib.Path('ep32-phase-statistics.json').write_text(json.dumps(report), encoding='utf-8')
names = ['plan', 'receive_plan', 'qp_issue', 'qp_finish', 'submit', 'publish', 'retire', 'wait', 'after_wait_to_join']
rows = []
for bs in ('32', '64', '128'):
    rows.append([int(bs), *[round(report[bs]['new'][name]['mean']-report[bs]['old'][name]['mean'], 3)
                            for name in names]])
output = json.dumps({'rounds':30,'unit':'us','new_minus_old':['bs', *names],'rows':rows},separators=(',', ':'))
assert len(output.encode()) <= 500
print(output)
