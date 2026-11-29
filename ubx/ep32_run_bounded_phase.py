"""Keep full qualification evidence green-local; emit a short phase receipt."""
import argparse
import contextlib
import json
import pathlib
import runpy
import traceback


REVISION = '188f69e3603146584b6cae4045106a9b148081c7'
PHASES = {
    'build': 'ep32_build_rdma_api.py',
    'api': 'ep32_test_rdma_api.py',
    'dispatch': 'ep32_test_dispatch_api.py',
}


def receipt_path(phase):
    return pathlib.Path('ep32-' + REVISION[:12] + '-' + phase + '.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
    phase = args['phase']
    assert phase in PHASES
    if phase != 'build':
        previous = 'build' if phase == 'api' else 'api'
        prior = json.loads(receipt_path(previous).read_text())
        assert prior['revision'] == REVISION and prior['passed'], 'Prerequisite phase has not passed'
    receipt = receipt_path(phase)
    log = receipt.with_suffix('.log')
    # An exclusive log claim prevents replay within this green session state.
    with log.open('x', encoding='utf-8') as stream:
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            passed = False
            error = None
            try:
                runpy.run_path(str(pathlib.Path(__file__).with_name(PHASES[phase])), run_name='__main__')
                passed = True
            except BaseException as exc:
                error = type(exc).__name__
                traceback.print_exc()
    result = {'revision': REVISION, 'phase': phase, 'passed': passed,
              'evidence': log.name}
    if error:
        result['error'] = error
    receipt.write_text(json.dumps(result), encoding='utf-8')
    output = json.dumps(result, separators=(',', ':'))
    assert len(output.encode()) <= 260
    print(output)
    raise SystemExit(0 if passed else 1)
