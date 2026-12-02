"""Run one instrumented smoke test to read pipeline stage status buffers."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from run import Controller, REVISIONS, SESSION, make_cases


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    args = args.get('args', args)
    root = Path.cwd() / 'fp8-ep16-20261201-205335'
    state = json.loads((root / 'state.json').read_text(encoding='utf-8'))
    case = make_cases()[0]
    previous_smoke = 'smoke-' + case['id']
    retry = previous_smoke + '-bootstrap-retry'
    pair = state['pair']
    if (state['session'] != SESSION or state['revisions'] != REVISIONS or
            state['status'] != 'STOPPED' or state['current_run'] != retry or
            pair != ['public_fp8', 'public_fp8_1'] or state['completed_cases'] or state['traces']):
        raise RuntimeError('expected the terminated multi dedicated smoke with no benchmark samples')

    first_diagnostic = 'smoke-multi-dedicated24-chunk512-stage-diagnostic'
    udma_demo = bool(args.get('udma_demo'))
    directory = root / ('native-udma-demo' if udma_demo else 'stage-diagnostic-verified')
    directory.mkdir()
    controller = Controller(directory, {'wait_seconds': args.get('wait_seconds', 21600)})
    controller.remote = state['remote']

    def prepare(host):
        controller.scp_to(host, controller.worker, controller.remote_for(host) + '/worker.py')
        return controller.worker_call(host, 'prepare-stage-diagnostic', {
            'expected': state['prepared'][host], 'prior_smokes': [previous_smoke, retry, first_diagnostic],
            'reuse_install': True,
            'udma_demo': udma_demo,
            'archive_sha256': state['archives']['multi']['sha256'],
            'routes_sha256': state['routes_sha256'],
        }, timeout=3700)

    with ThreadPoolExecutor(max_workers=2) as pool:
        prepared = dict(zip(pair, pool.map(prepare, pair)))
    if any(result['status'] != 'DIAGNOSTIC_READY' for result in prepared.values()):
        raise RuntimeError('diagnostic builds are not ready')

    controller.state['status'] = 'WAITING_FOR_PAIR'
    controller.save()
    controller.wait_idle(pair, controller.wait_budget)
    config = dict(case=case, run_id='native-udma-16rank-24qp' if udma_demo else first_diagnostic + '-installed',
                  profile=False, iterations=1, case_timeout=300, comm_id=state['bootstrap'],
                  domain=212 if udma_demo else 209, revision=REVISIONS['multi'], udma_demo=udma_demo)

    def launch(device_host):
        index, host = device_host
        return controller.worker_call(host, 'run', dict(config, rank_start=index * 8,
                                      diagnostic_sha256=prepared[host]['sha256']), timeout=360)

    controller.state['status'] = 'RUNNING'
    controller.save()
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = dict(zip(pair, pool.map(launch, enumerate(pair))))
    controller.state.update(status='DIAGNOSTIC_DONE', outcomes=outcomes)
    controller.save()
    print(json.dumps(outcomes, separators=(',', ':')))
    if any(result['status'] != 'DIAGNOSTIC_COMPLETE' for result in outcomes.values()):
        raise RuntimeError('diagnostic smoke did not launch on both hosts')
    if not udma_demo and not all(rank['stages'] for result in outcomes.values() for rank in result['ranks']):
        raise RuntimeError('one or more ranks exited before producing stage status')


if __name__ == '__main__':
    main()
