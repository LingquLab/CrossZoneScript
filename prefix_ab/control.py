"""Pinned original-vs-extracted prefix experiment, with ABBA process order."""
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
sys.path.insert(0, str(HERE.parent / 'route_allgather'))
from prepare import HOSTS, connect, execute
from run import IDLE

STATE = Path('evidence/prefix-ab-final')


def call(host, action, options):
    source = (HERE / 'remote.py').read_text()
    compile(source, 'prefix_ab_remote.py', 'exec')
    command = ('docker exec -i deepep_test /usr/local/python3.12.13/bin/python -c '
               + shlex.quote(source) + ' ' + shlex.quote(action))
    client = connect(host)
    try:
        return {'host': host, **execute(client, command, json.dumps(options).encode(),
                                        timeout=1350 if action == 'run' else 420)}
    finally:
        client.close()


def parallel(action, options):
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(lambda item: call(item[1], action, {**options, 'node_rank': item[0]}),
                             enumerate(HOSTS)))


def wait_idle():
    deadline = time.monotonic() + 120
    def inspect(host):
        client = connect(host)
        try:
            return {'host': host, **execute(client, 'python3 -c ' + shlex.quote(IDLE), timeout=30)}
        finally:
            client.close()
    while True:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(inspect, HOSTS))
        (STATE / 'last-idle.json').write_text(json.dumps(rows, indent=2))
        if all(r.get('ok') for r in rows):
            return
        assert time.monotonic() < deadline, 'Devices busy/indeterminate; no block started'
        time.sleep(min(5, max(0, deadline-time.monotonic())))


def describe(values):
    s = sorted(values)
    p = (len(s) - 1) * 0.95
    i = int(p)
    return dict(count=len(s), min=s[0], median=statistics.median(s), mean=statistics.mean(s),
                p95=s[i]+(s[min(i+1,len(s)-1)]-s[i])*(p-i), max=s[-1])


if __name__ == '__main__':
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    STATE.mkdir(parents=True, exist_ok=True)
    action = options['action']
    manifest = json.loads((HERE / 'manifest.json').read_text())
    if action == 'prepare':
        assert not (STATE / 'experiment.json').exists(), 'Inspect prior preparation instead of replaying'
        identity = dict(experiment_id='prefix-ab-' + datetime.datetime.now(
                        datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
        (STATE / 'experiment.json').write_text(json.dumps(identity))
        result = call(HOSTS[0], 'prepare', {**identity, 'manifest': manifest,
                      'header': (HERE/'extracted_mega_moe.hpp').read_text(),
                      'benchmark': (HERE/'benchmark.py').read_text(),
                      'probe': (HERE/'hccl_probe.py').read_text()})
        (STATE / 'prepare.json').write_text(json.dumps(result, indent=2))
        assert result.get('ok'), 'Preparation failed; read saved evidence before retrying'
    else:
        assert json.loads((STATE / 'prepare.json').read_text())['ok']
        identity = json.loads((STATE / 'experiment.json').read_text())
        if action == 'deploy':
            result = dict(**identity, results=parallel('deploy', identity))
            result['all_ok'] = all(r.get('ok') for r in result['results'])
            (STATE / 'deploy.json').write_text(json.dumps(result, indent=2))
            assert result['all_ok'], 'Deployment failed'
        elif action == 'preflight':
            assert json.loads((STATE / 'deploy.json').read_text())['all_ok']
            wait_idle()
            rows = parallel('preflight', identity)
            result = dict(**identity, results=rows, all_ok=all(r.get('ok') for r in rows))
            (STATE / 'preflight.json').write_text(json.dumps(result, indent=2))
            assert result['all_ok'], 'Minimum collective failed; measured blocks not started'
        elif action == 'block':
            assert json.loads((STATE / 'preflight.json').read_text())['all_ok']
            assert json.loads((STATE / 'deploy.json').read_text())['all_ok']
            block = options['block']
            assert isinstance(block, int) and 0 <= block < 4
            assert not (STATE / f'block_{block}.json').exists(), 'Block already has results; do not replay'
            if block:
                assert json.loads((STATE / f'block_{block-1}.json').read_text())['all_ok']
            audits = parallel('audit', identity)
            assert all(r.get('ok') for r in audits), 'Runtime hashes changed'
            wait_idle()
            port = 30012 + block
            command = 'import socket,json; s=socket.socket(); s.bind(("0.0.0.0",'+str(port)+')); s.close(); print(json.dumps({"ok":True}))'
            client = connect(HOSTS[0])
            try:
                assert execute(client, 'python3 -c ' + shlex.quote(command))['ok'], 'Port occupied'
            finally:
                client.close()
            request = dict(**identity, arm=manifest['order'][block], block=block)
            started = STATE / f'block_{block}.started.json'
            assert not started.exists(), 'A previous launch has uncertain effects; inspect it'
            started.write_text(json.dumps(request))
            rows = parallel('run', request)
            result = dict(**request, results=rows, all_ok=all(r.get('ok') for r in rows))
            (STATE / f'block_{block}.json').write_text(json.dumps(result, indent=2))
            assert result['all_ok'], 'Block failed; read saved logs without replaying'
        elif action == 'device_diagnose':
            result = dict(**identity, results=parallel('device_diagnose', identity))
        elif action == 'runtime_diagnose':
            result = dict(**identity, results=parallel('runtime_diagnose', identity))
        elif action == 'preflight_diagnose':
            result = dict(**identity, saved_preflight=json.loads((STATE / 'preflight.json').read_text()),
                          results=parallel('preflight_diagnose', identity))
        elif action == 'diagnose':
            result = dict(**identity, results=parallel('diagnose', identity))
        elif action == 'collect':
            assert all(json.loads((STATE/f'block_{i}.json').read_text())['all_ok'] for i in range(4))
            nodes = parallel('collect', identity)
            (STATE / 'collection.json').write_text(json.dumps(nodes, indent=2))
            assert all(r.get('ok') for r in nodes), 'Collection failed; inspect saved results'
            blocks = []
            for i, arm in enumerate(manifest['order']):
                ranks = sorted([r for node in nodes for b in node['blocks'] if b['block'] == i
                                for r in b['ranks']], key=lambda r:r['rank'])
                assert [r['rank'] for r in ranks] == list(range(64))
                assert all(r['inclusive_slowest_rank_us'] == ranks[0]['inclusive_slowest_rank_us'] for r in ranks)
                assert all(len(r['metadata_us']) == 10 and all(len(s)==32 for s in r['metadata_us']) for r in ranks)
                blocks.append(dict(block=i, arm=arm, ranks=ranks))
            for rank in range(64):
                assert len({b['ranks'][rank]['input_sha256'] for b in blocks}) == 1, 'Inputs differed'
                assert len({b['ranks'][rank]['output_sha256'] for b in blocks}) == 1, 'Outputs differed'
            summaries = []
            for b in blocks:
                values = [v for r in b['ranks'] for s in r['metadata_us'] for v in s]
                critical = [max(r['metadata_us'][j][c] for r in b['ranks'] for c in range(32)) for j in range(10)]
                summaries.append(dict(block=b['block'], arm=b['arm'],
                    inclusive_us=describe(b['ranks'][0]['inclusive_slowest_rank_us']),
                    metadata_us=describe(values), slowest_metadata_per_capture_us=describe(critical)))
            arms = {}
            for arm in ('A', 'B'):
                selected = [b for b in blocks if b['arm'] == arm]
                arms[arm] = dict(
                    inclusive_us=describe([v for b in selected for v in b['ranks'][0]['inclusive_slowest_rank_us']]),
                    metadata_us=describe([v for b in selected for r in b['ranks'] for s in r['metadata_us'] for v in s]))
            comparisons = []
            for node in nodes:
                a = {e['source_sha256']:e for e in node['binaries']['A']}
                b = {e['source_sha256']:e for e in node['binaries']['B']}
                assert a.keys() == b.keys()
                comparisons.append(dict(host=node['host'], kernels=[dict(source_sha256=k,
                    executable_sections_equal=a[k]['executable_sections']==b[k]['executable_sections'],
                    executable_sections_present=bool(a[k]['executable_sections']) and bool(b[k]['executable_sections']),
                    binary_equal=a[k]['binary_sha256']==b[k]['binary_sha256'],
                    compiler_options_equal=a[k]['compiler_options']==b[k]['compiler_options']) for k in a]))
            result = dict(**identity, all_ok=True, order=manifest['order'], blocks=summaries, arms=arms,
                inclusive_B_over_A=arms['B']['inclusive_us']['median']/arms['A']['inclusive_us']['median'],
                metadata_B_over_A=arms['B']['metadata_us']['median']/arms['A']['metadata_us']['median'],
                input_hashes_identical_across_arms=True, output_hashes_identical_across_arms=True,
                native_and_python_identical=True, changed_runtime_files=[manifest['header']],
                binary_comparison=comparisons, archives=[n['archive'] for n in nodes])
            (STATE / 'summary.json').write_text(json.dumps(result, indent=2))
        else:
            raise ValueError(action)
    print(json.dumps(result))
