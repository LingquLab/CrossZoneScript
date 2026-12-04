"""Poll EP64 occupancy once per minute, then run the pinned same-shape comparison."""
import argparse
import concurrent.futures
import datetime
import json
import logging
from pathlib import Path
import shlex
import statistics
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'route_allgather'))
from prepare import HOSTS, connect, execute
from run import IDLE

MANIFEST = json.loads((HERE/'candidate.json').read_text())
COMMIT = MANIFEST['candidate_commit']
STATE = Path('evidence/internal-allgather')/COMMIT/'watch-and-test'


def save(name, value):
    (STATE/name).write_text(json.dumps(value, indent=2))


def inspect(host):
    try:
        client = connect(host)
        try:
            return dict(host=host, **execute(client, 'python3 -c '+shlex.quote(IDLE), timeout=30))
        finally:
            client.close()
    except Exception as error:
        return dict(host=host, ok=False, error=type(error).__name__, devices=['indeterminate']*8)


def wait_idle(deadline, phase):
    rounds = 0
    while True:
        start = time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(inspect, HOSTS))
        rounds += 1
        idle = all(r.get('ok') and r.get('devices') == ['idle']*8 for r in rows)
        snapshot = dict(phase=phase, utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        rounds=rounds, interval_seconds=60, all_64_devices_idle=idle,
                        health_warnings_ignored=True, results=rows)
        save('latest-occupancy.json', snapshot)
        with (STATE/'occupancy-history.jsonl').open('a') as stream:
            stream.write(json.dumps(snapshot)+'\n')
        if idle:
            return True
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(60, max(0, 60-(time.monotonic()-start)), remaining))


def call(node, host, action, identity):
    try:
        options = dict(**identity, candidate_commit=COMMIT, node_rank=node)
        if action == 'deploy':
            options['probe'] = (HERE.parent/'prefix_ab/hccl_probe.py').read_text()
            python = '/usr/local/python3.12.13/bin/python'
        else:
            python = f'/deepep-test/internal-allgather-env/{COMMIT}/bin/python'
        source = (HERE/'remote_test.py').read_text()
        command = ('docker exec deepep_test '+python+' -c '+shlex.quote(source)
                   +' '+action+' '+shlex.quote(json.dumps(options)))
        client = connect(host)
        try:
            result = execute(client, command, timeout=1350 if action == 'run' else 300)
        finally:
            client.close()
        return dict(host=host, **result)
    except Exception as error:
        return dict(host=host, ok=False, error=type(error).__name__)


def parallel(action, identity, stage=None):
    stage = stage or action
    marker = STATE/(stage+'.started.json')
    assert not marker.exists(), 'Prior action exists; inspect saved results without replay'
    save(marker.name, dict(action=action, **identity))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda item:call(item[0],item[1],action,identity), enumerate(HOSTS)))
    result = dict(action=action, all_ok=all(r.get('ok') for r in rows), results=rows, **identity)
    save(stage+'.json', result)
    return result


def describe(values):
    values = sorted(values)
    p = (len(values)-1)*0.95
    i = int(p)
    return dict(count=len(values), min=values[0], median=statistics.median(values),
                mean=statistics.mean(values), p95=values[i]+(values[min(i+1,len(values)-1)]-values[i])*(p-i),
                max=values[-1])


def collect(identity):
    result = parallel('collect', identity)
    assert result['all_ok'], 'Read saved collection results before recovery'
    nodes = result['results']
    ranks = sorted([r for node in nodes for r in node['ranks']], key=lambda r:r['rank'])
    assert [r['rank'] for r in ranks] == list(range(64))
    expected = {k:v for k,v in MANIFEST['config'].items() if k != 'ep'}
    assert all(r['config'] == expected and r['world'] == 64 for r in ranks)
    assert all(r['route_communication_inside_kernel'] and not r['framework_route_collectives'] for r in ranks)
    assert all(v['counts_equal'] for r in ranks for v in r['validation'])
    samples = ranks[0]['inclusive_slowest_rank_us']
    assert all(r['inclusive_slowest_rank_us'] == samples for r in ranks)
    assert all(len(samples[mode]) == 20 for mode in ('baseline','allgather'))
    timings = {mode:describe(values) for mode,values in samples.items()}
    summary = dict(**identity, candidate_commit=COMMIT, all_ok=True, ranks=64,
                   config=MANIFEST['config'], health_warnings_ignored=True,
                   baseline='Original metadata algorithm in the same package/allocation layout',
                   inclusive_slowest_rank_us=timings,
                   allgather_over_baseline=timings['allgather']['median']/timings['baseline']['median'],
                   metadata_us={mode:describe([v for node in nodes for v in node['metadata_us'][mode]])
                                for mode in ('baseline','allgather')},
                   bitwise_equal_checks=sum(v['output_equal'] for r in ranks for v in r['validation']),
                   correctness_checks=sum(len(r['validation']) for r in ranks),
                   max_abs_error=max(v['max_abs_error'] for r in ranks for v in r['validation']),
                   expected_trace_json=128, expected_trace_csv=128,
                   archives=[node['archive'] for node in nodes],
                   numerical_correctness_tested=True, cross_rank_clocks_aligned=False)
    save('summary.json', summary)
    return summary


def main(options):
    STATE.mkdir(parents=True, exist_ok=True)
    if options['action'] == 'diagnose':
        identity_path = STATE/('isolated-identity.json' if (STATE/'isolated-identity.json').exists() else 'identity.json')
        identity = dict(run_id=json.loads(identity_path.read_text())['run_id'])
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(lambda item:call(item[0],item[1],'diagnose',identity), enumerate(HOSTS)))
        phases = {}
        for phase in ('deploy','audit','preflight','preflight_isolated','run'):
            path = STATE/(phase+'.json')
            if path.exists():
                phases[phase] = json.loads(path.read_text())
        result = dict(**identity,candidate_commit=COMMIT,phases=phases,diagnostics=rows,
                      benchmark_started=(STATE/'run.started.json').exists(),health_warnings_ignored=True)
        save('diagnostics.json',result)
        return result
    if options['action'] == 'status':
        names = ('identity.json','isolated-identity.json','latest-occupancy.json','deploy.json','audit.json','preflight.json','preflight_isolated.json','run.json','summary.json')
        result = {}
        for name in names:
            path = STATE/name
            if path.exists():
                value = json.loads(path.read_text())
                if name in ('deploy.json','audit.json','preflight.json','run.json'):
                    value['results'] = [{k:v for k,v in row.items() if k != 'ranks'} for row in value['results']]
                result[name] = value
        return result
    if options['action'] == 'retry_isolated_preflight':
        assert json.loads((STATE/'deploy.json').read_text())['all_ok']
        assert json.loads((STATE/'audit.json').read_text())['all_ok']
        assert not json.loads((STATE/'preflight.json').read_text())['all_ok']
        path = STATE/'isolated-identity.json'
        if path.exists():
            identity = json.loads(path.read_text())
        else:
            assert not (STATE/'run.started.json').exists(), 'Inspect prior benchmark effects before recovery'
            original = json.loads((STATE/'identity.json').read_text())['run_id']
            identity = dict(run_id=original+'-isolated')
            save(path.name, identity)
        deadline = time.monotonic()+options.get('watch_seconds',3600)
        for action, stage in (('preflight','preflight_isolated'),('run','run')):
            existing = STATE/(stage+'.json')
            if existing.exists():
                assert json.loads(existing.read_text())['all_ok'], 'Diagnose failed recovery without replay'
                continue
            assert not (STATE/(stage+'.started.json')).exists(), 'Inspect incomplete prior recovery effects'
            if not wait_idle(deadline,'waiting_before_'+stage):
                return dict(**identity,status='WAITING_FOR_IDLE',next_phase=stage,interval_seconds=60,
                            health_warnings_ignored=True)
            result = parallel(action,identity,stage=stage)
            assert result['all_ok'], 'Read saved '+stage+' results without replay'
        return collect(identity)
    assert options['action'] in ('watch_and_test', 'resume_watch')
    if options['action'] == 'watch_and_test':
        assert not (STATE/'identity.json').exists(), 'Inspect an existing watch instead of duplicating it'
        identity = dict(run_id='internal-route-allgather-'+datetime.datetime.now(
            datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
        save('identity.json', dict(**identity,candidate_commit=COMMIT,interval_seconds=60,health_warnings_ignored=True))
    else:
        identity = dict(run_id=json.loads((STATE/'identity.json').read_text())['run_id'])
    if (STATE/'summary.json').exists():
        return json.loads((STATE/'summary.json').read_text())
    deadline = time.monotonic()+options.get('watch_seconds',3600)
    for phase in ('deploy','audit','preflight','run'):
        existing = STATE/(phase+'.json')
        if existing.exists():
            assert json.loads(existing.read_text())['all_ok'], 'A failed stage requires diagnosis, not replay'
            continue
        assert not (STATE/(phase+'.started.json')).exists(), 'Inspect prior incomplete effects before continuing'
        if phase != 'audit' and not wait_idle(deadline,'waiting_before_'+phase):
            return dict(**identity,status='WAITING_FOR_IDLE',next_phase=phase,interval_seconds=60,
                        health_warnings_ignored=True)
        result = parallel(phase,identity)
        assert result['all_ok'], 'Read saved '+phase+' results without replay'
    return collect(identity)


if __name__ == '__main__':
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file',required=True,type=Path)
    print(json.dumps(main(json.loads(parser.parse_args().args_file.read_text()))))
