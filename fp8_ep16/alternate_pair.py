"""Qualify the alternate two-host path and run the pending EP16 matrix."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re

from run import Controller, REVISIONS, SESSION, dump, make_cases


ORIGINAL_PAIR = ('public_fp8', 'public_fp8_1')
ALTERNATE_PAIR = ('public_fp8', 'public_fp8_2')


def validate_and_run(controller, original, manifests, pair):
    smoke = 'smoke-multi-dedicated24-chunk512'
    finished = [smoke, smoke + '-bootstrap-retry', smoke + '-stage-diagnostic',
                smoke + '-stage-diagnostic-installed', 'native-udma-16rank-24qp']

    def prepare(host):
        prior = finished if host in ORIGINAL_PAIR else []
        controller.scp_to(host, controller.worker, controller.remote_for(host) + '/worker.py')
        manifest = controller.worker_call(host, 'validate', dict(
            expected=manifests[host], revisions=REVISIONS, archives=original['archives'],
            routes_sha256=original['routes_sha256'], finished_runs=prior), timeout=300)
        demo = controller.worker_call(host, 'prepare-stage-diagnostic', dict(
            expected=manifest, prior_smokes=prior, udma_demo=True, reuse_udma_demo=bool(prior),
            archive_sha256=original['archives']['multi']['sha256'],
            routes_sha256=original['routes_sha256']), timeout=1300)
        if manifest['status'] != 'PREPARED' or demo['status'] != 'DIAGNOSTIC_READY':
            raise RuntimeError('build verification failed on ' + host)
        return manifest, demo['sha256']

    with ThreadPoolExecutor(max_workers=2) as pool:
        builds = dict(zip(pair, pool.map(prepare, pair)))
    controller.state.update(status='WAITING_FOR_PAIR', prepared={host: build[0] for host, build in builds.items()})
    controller.save()
    configurations = [(24, 16, 214), (2, 1, 215)] if pair == ORIGINAL_PAIR else [(24, 16, 213)]
    suffix = '-retest-fp8-1' if pair == ORIGINAL_PAIR else '-fp8-2'
    summaries = {}
    for qp_count, six_port_count, domain in configurations:
        outcomes = run_demo(controller, builds, pair, qp_count, six_port_count, domain, suffix)
        summaries[str(qp_count)] = {
            host: {'rank_pass': sum(rank['correct'] and rank['exit_code'] == 0 for rank in result['ranks']),
                   'exit_codes': [rank['exit_code'] for rank in result['ranks']],
                   'cq_status': sorted({int(word) for rank in result['ranks'] for line in rank['evidence']
                                        if 'debug words:' in line
                                        for word in re.findall(r'\bd(?:[6-9]|[12][0-9])=(\d+)', line)})}
            for host, result in outcomes.items()}
        controller.state['native_udma_comparison'] = summaries
        controller.save()
        if qp_count == 24 and all(row['rank_pass'] == 8 for row in summaries['24'].values()):
            controller.state['native_udma'] = 'PASS'
            controller.save()
            controller.run_matrix(suffix=suffix)
            return
    controller.state.update(status='STOPPED', native_udma='FAIL', detail='24-QP native payload validation failed')
    controller.save()
    print(json.dumps(dict(status='UDMA_FAILED', pair=pair, comparison=summaries, completed_cases=0, traces=0)))


def run_demo(controller, builds, pair, qp_count, six_port_count, domain, suffix):
    controller.state['status'] = 'WAITING_FOR_PAIR'
    controller.save()
    controller.wait_idle(list(pair), controller.wait_budget)
    run_id = f'native-udma-16rank-{qp_count}qp{suffix}'
    config = dict(case=make_cases()[0], run_id=run_id, profile=False, iterations=1, case_timeout=300,
                  comm_id=controller.state['bootstrap'], domain=domain, revision=REVISIONS['multi'],
                  udma_demo=True, demo_qps=[qp_count, six_port_count])
    dump(controller.root / (run_id + '.claimed.json'), config)
    controller.state.update(status='RUNNING', current_run=run_id)
    controller.save()

    def launch(item):
        index, host = item
        return controller.worker_call(host, 'run', dict(config, rank_start=index * 8,
                                      diagnostic_sha256=builds[host][1]), timeout=360)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = dict(zip(pair, pool.map(launch, enumerate(pair))))
    controller.state.setdefault('native_udma_outcomes', {})[str(qp_count)] = outcomes
    controller.save()
    for index, host in enumerate(pair):
        result = outcomes[host]
        ranks = result.get('ranks', [])
        if (result['status'] != 'DIAGNOSTIC_COMPLETE' or
                [rank['rank'] for rank in ranks] != list(range(index * 8, index * 8 + 8)) or
                any(type(rank['exit_code']) is not int for rank in ranks)):
            raise RuntimeError('native UDMA rank exits incomplete on ' + host)
    return outcomes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    args = args.get('args', args)
    pair = ORIGINAL_PAIR if args.get('retest_original_pair') else ALTERNATE_PAIR
    root = Path.cwd() / 'fp8-ep16-20261201-205335'
    original = json.loads((root / 'state.json').read_text(encoding='utf-8'))
    native = json.loads((root / 'native-udma-demo/state.json').read_text(encoding='utf-8'))
    if (original['session'] != SESSION or original['revisions'] != REVISIONS or original['status'] != 'STOPPED' or
            original['pair'] != ['public_fp8', 'public_fp8_1'] or original['completed_cases'] or original['traces'] or
            native['status'] != 'DIAGNOSTIC_DONE' or not all(
                native['outcomes'][host]['status'] == 'DIAGNOSTIC_COMPLETE' and
                len(native['outcomes'][host]['ranks']) == 8 and
                all(rank['exit_code'] == 1 for rank in native['outcomes'][host]['ranks'])
                for host in original['pair'])):
        raise RuntimeError('expected completed native UDMA failures on the original pair')

    manifests = dict(original['prepared'])
    if pair == ALTERNATE_PAIR:
        for path in sorted(root.glob('recovery-evidence-*/state.json'), reverse=True):
            saved = json.loads(path.read_text(encoding='utf-8'))
            identity = ('session', 'revisions', 'remote', 'archives', 'routes_sha256')
            if all(saved.get(key) == original[key] for key in identity) and pair[1] in saved.get('prepared', {}):
                manifests[pair[1]] = saved['prepared'][pair[1]]
                break
    if any(host not in manifests for host in pair):
        raise RuntimeError('saved build manifest missing for selected pair')
    if manifests[pair[0]]['hostname'] == manifests[pair[1]]['hostname']:
        raise RuntimeError('selected pair must consist of two distinct hosts')

    directory = root / ('retest-fp8-1' if pair == ORIGINAL_PAIR else 'alternate-fp8-2')
    directory.mkdir()
    controller = Controller(directory, {'wait_seconds': args.get('wait_seconds', 86400)})
    controller.source_root = root
    controller.remote = original['remote']
    controller.state.update(remote=controller.remote, pair=list(pair), bootstrap=original['bootstrap'],
                            routes_sha256=original['routes_sha256'],
                            rank_mapping={pair[0]: list(range(8)), pair[1]: list(range(8, 16))})
    controller.save()
    try:
        validate_and_run(controller, original, manifests, pair)
    except Exception as error:
        controller.state.update(status='STOPPED', error_type=type(error).__name__, detail=str(error))
        controller.save()
        raise


if __name__ == '__main__':
    main()
