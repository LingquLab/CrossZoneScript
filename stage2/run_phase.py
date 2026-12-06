"""Scoped phase driver: exact candidate, original hardware checks, compact egress."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import sys

import build_combine_host81 as build
import verify_combine_host81 as verify
import bench_clock_align_host81 as bench

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
args = json.loads(Path(parser.parse_args().args_file).read_text())
assert set(args) <= {'phase', 'mask', 'with_dispatch'}
phase = args['phase']
mask = args.get('mask', 15)
assert type(mask) is int and 0 <= mask <= 15
assert phase in ('build', 'verify', 'bench')
verify.OPT_MASK = bench.OPT_MASK = str(mask)
if args.get('with_dispatch'):
    sys.argv.append('--with-dispatch')
stream = io.StringIO()
status = {'phase': phase, 'revision': build.EXPECTED_SHA, 'mask': mask, 'root': build.REMOTE_ROOT}
try:
    with contextlib.redirect_stdout(stream):
        {'build': build.main, 'verify': verify.main, 'bench': bench.main}[phase]()
    lines = stream.getvalue().splitlines()
    raw = json.loads(next(x for x in reversed(lines) if x.strip()))
    Path('stage2-' + phase + '-mask' + str(mask) + '.saved-result.json').write_text(json.dumps(raw, indent=2))
    status['status'] = raw.get('status')
    if phase == 'build':
        for key in ['wheel_sha256', 'cann', 'timings', 'error']:
            if key in raw:status[key] = raw[key]
        assert raw['status'] == 'BUILD_AND_CPU_IMPORT_PASS'
    elif phase == 'verify':
        for key in ['pre','post','d0_st','d1_st','worker','summary','d0_err','d1_err','worker_err','pre_detail']:
            if key in raw:status[key] = raw[key]
        assert raw['status'] == 'PASS'
    else:
        for key in ['pre','post','combine','disp_d0','disp_d1','combine_err','disp_d0_err','disp_d1_err']:
            if key in raw:status[key] = raw[key]
        assert raw['status'] == 'PASS'
        assert set(raw['combine']) == {mode + '_bs' + str(bs) for mode in ['v0','v1','v2'] for bs in [32,64,128]}
        if args.get('with_dispatch'):
            assert set(raw['disp_d0']) == set(raw['disp_d1']) == {'bs32','bs64','bs128'}
    passed = True
except Exception as exc:
    passed = False
    Path('stage2-' + phase + '-mask' + str(mask) + '.captured.log').write_text(stream.getvalue())
    status.update(status='FAIL', error=type(exc).__name__ + ': ' + str(exc)[-500:])
text = json.dumps(status, ensure_ascii=True, separators=(',', ':'))
assert len(text.encode()) < 3200, 'Keep detailed evidence green-local; compact result too large'
Path('stage2-' + phase + '-mask' + str(mask) + '.compact-result.json').write_text(text)
print(text)
sys.exit(0 if passed else 1)
