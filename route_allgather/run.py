"""Audit, gate on idle devices, execute and summarize the same-spec comparison."""
import argparse
import concurrent.futures
import datetime
import json
import logging
from pathlib import Path
import shlex
import statistics
import time

from prepare import HERE, HOSTS, connect, execute

IDLE = r'''import concurrent.futures,json,re,subprocess

def one(i):
    try:
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=10)
        if p.returncode!=0:return 'indeterminate'
        if re.search(r'Process id\s*:',p.stdout):return 'busy'
        return 'idle' if re.search(r'NPU ID\s*:\s*'+str(i)+r'(\s|$)',p.stdout) else 'indeterminate'
    except Exception:return 'indeterminate'
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:states=list(pool.map(one,range(8)))
print(json.dumps({'ok':all(s=='idle' for s in states),'devices':states}))
'''


def call(host, action, options):
    client = connect(host)
    try:
        if action == 'idle':
            command = 'python3 -c ' + shlex.quote(IDLE)
            timeout = 30
        else:
            source = (HERE / 'remote_run.py').read_text()
            compile(source, 'remote_run.py', 'exec')
            sha = options['candidate_commit']
            python = f'/deepep-test/route-allgather-env/{sha}/bin/python'
            command = 'docker exec deepep_test ' + python + ' -c ' + shlex.quote(source)
            command += ' ' + action + ' ' + shlex.quote(json.dumps(options))
            timeout = 1350 if action == 'run' else 240
        return {'host': host, **execute(client, command, timeout=timeout)}
    finally:
        client.close()


def parallel(action, options):
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(lambda item: call(item[1], action, {**options, 'node_rank': item[0]}),
                             enumerate(HOSTS)))


def describe(values):
    return dict(count=len(values), min=min(values), median=statistics.median(values),
                mean=statistics.mean(values), max=max(values))


if __name__ == '__main__':
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text())
    manifest = json.loads((HERE / 'candidate.json').read_text())
    sha = manifest['candidate_commit']
    evidence = Path('evidence/route-allgather') / sha
    evidence.mkdir(parents=True, exist_ok=True)
    action = args['action']
    if action == 'run':
        assert json.loads((evidence / 'deploy.json').read_text())['all_ok']
        audit = parallel('audit', {'candidate_commit': sha})
        (evidence / 'audit.json').write_text(json.dumps(audit, indent=2))
        assert all(r.get('ok') for r in audit), 'Runtime verification failed; NPU work not started'
        deadline = time.monotonic() + 120
        while True:
            idle = parallel('idle', {})
            (evidence / 'idle-before-run.json').write_text(json.dumps(idle, indent=2))
            if all(r.get('ok') for r in idle):
                break
            assert time.monotonic() < deadline, 'Required devices remain busy/indeterminate; no test started'
            time.sleep(min(5, max(0, deadline-time.monotonic())))
        options = dict(candidate_commit=sha, run_id='route-allgather-' + datetime.datetime.now(
                       datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
        # Persist the launch identity before side effects so recovery never guesses or replays.
        (evidence / 'run-options.json').write_text(json.dumps(options))
        results = parallel('run', options)
        result = dict(**options, results=results, all_ok=all(r.get('ok') for r in results))
        (evidence / 'run.json').write_text(json.dumps(result, indent=2))
    elif action == 'diagnose':
        options = json.loads((evidence / 'run-options.json').read_text())
        result = dict(**options, results=parallel('diagnose', options), all_ok=True)
    elif action == 'collect':
        assert json.loads((evidence / 'run.json').read_text())['all_ok']
        options = json.loads((evidence / 'run-options.json').read_text())
        results = parallel('collect', options)
        (evidence / 'collection-details.json').write_text(json.dumps(results, indent=2))
        assert all(r.get('ok') for r in results), 'Trace or result validation failed'
        ranks = sorted([r for node in results for r in node['ranks']], key=lambda r:r['rank'])
        assert [r['rank'] for r in ranks] == list(range(64))
        assert all(v['counts_equal'] for r in ranks for v in r['validation'])
        samples = ranks[0]['inclusive_slowest_rank_us']
        assert all(r['inclusive_slowest_rank_us'] == samples for r in ranks)
        timing = {mode: describe(values) for mode, values in samples.items()}
        result = dict(**options, all_ok=True, ranks=64, config=ranks[0]['config'],
                      inclusive_slowest_rank_us=timing,
                      allgather_over_baseline=timing['allgather']['median']/timing['baseline']['median'],
                      metadata_us={mode:describe([v for r in results for v in r['metadata_us'][mode]])
                                   for mode in ('baseline','allgather')},
                      bitwise_equal_checks=sum(v['output_equal'] for r in ranks for v in r['validation']),
                      correctness_checks=len(ranks)*2,
                      max_abs_error=max(v['max_abs_error'] for r in ranks for v in r['validation']),
                      expected_trace_json=128, archives=[r['archive'] for r in results])
        (evidence / 'summary.json').write_text(json.dumps(result, indent=2))
    else:
        raise ValueError(action)
    print(json.dumps(result))
    if not result['all_ok']:
        raise SystemExit(1)
