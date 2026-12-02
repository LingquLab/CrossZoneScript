"""Qualify the alternate two-host path and run the pending EP16 matrix."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from run import Controller, REVISIONS, SESSION, dump, make_cases


PAIR = ('public_fp8', 'public_fp8_2')


def run_alternate(controller, original, manifests):
    smoke = 'smoke-multi-dedicated24-chunk512'
    finished = [smoke, smoke + '-bootstrap-retry', smoke + '-stage-diagnostic',
                smoke + '-stage-diagnostic-installed', 'native-udma-16rank-24qp']

    def prepare(host):
        prior = finished if host == PAIR[0] else []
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
        builds = dict(zip(PAIR, pool.map(prepare, PAIR)))
    controller.state.update(status='WAITING_FOR_PAIR', prepared={host: build[0] for host, build in builds.items()})
    controller.save()
    controller.wait_idle(list(PAIR), controller.wait_budget)

    run_id = 'native-udma-16rank-24qp-fp8-2'
    config = dict(case=make_cases()[0], run_id=run_id, profile=False, iterations=1, case_timeout=300,
                  comm_id=original['bootstrap'], domain=213, revision=REVISIONS['multi'], udma_demo=True)
    dump(controller.root / (run_id + '.claimed.json'), config)
    controller.state.update(status='RUNNING', current_run=run_id)
    controller.save()

    def launch(item):
        index, host = item
        return controller.worker_call(host, 'run', dict(config, rank_start=index * 8,
                                      diagnostic_sha256=builds[host][1]), timeout=360)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = dict(zip(PAIR, pool.map(launch, enumerate(PAIR))))
    controller.state['native_udma_outcomes'] = outcomes
    controller.save()
    for index, host in enumerate(PAIR):
        result = outcomes[host]
        ranks = result.get('ranks', [])
        if (result['status'] != 'DIAGNOSTIC_COMPLETE' or
                [rank['rank'] for rank in ranks] != list(range(index * 8, index * 8 + 8)) or
                any(rank['exit_code'] != 0 or not rank['correct'] for rank in ranks)):
            raise RuntimeError('native UDMA payload verification failed on the alternate pair')
    controller.state['native_udma'] = 'PASS'
    controller.save()
    controller.run_matrix(suffix='-fp8-2')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    args = args.get('args', args)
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
    for path in sorted(root.glob('recovery-evidence-*/state.json'), reverse=True):
        saved = json.loads(path.read_text(encoding='utf-8'))
        identity = ('session', 'revisions', 'remote', 'archives', 'routes_sha256')
        if all(saved.get(key) == original[key] for key in identity) and PAIR[1] in saved.get('prepared', {}):
            manifests[PAIR[1]] = saved['prepared'][PAIR[1]]
            break
    if any(host not in manifests for host in PAIR):
        raise RuntimeError('saved build manifest missing for alternate pair')
    if manifests[PAIR[0]]['hostname'] == manifests[PAIR[1]]['hostname']:
        raise RuntimeError('alternate pair must be two distinct hosts')

    directory = root / 'alternate-fp8-2'
    directory.mkdir()
    controller = Controller(directory, {'wait_seconds': args.get('wait_seconds', 86400)})
    controller.source_root = root
    controller.remote = original['remote']
    controller.state.update(remote=controller.remote, pair=list(PAIR), bootstrap=original['bootstrap'],
                            routes_sha256=original['routes_sha256'],
                            rank_mapping={PAIR[0]: list(range(8)), PAIR[1]: list(range(8, 16))})
    controller.save()
    try:
        run_alternate(controller, original, manifests)
    except Exception as error:
        controller.state.update(status='STOPPED', error_type=type(error).__name__, detail=str(error))
        controller.save()
        raise


if __name__ == '__main__':
    main()
