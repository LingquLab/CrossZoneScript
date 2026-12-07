"""Run EP16 RDMA proportions and profile modes serially on the shared devices."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision, attempt, cases = args['revision'], args['attempt'], args['cases']
    for bs, percent, profile_mode in cases:
        assert type(bs) is int and bs in (32, 64, 128, 256, 512)
        assert type(percent) in (int, float) and 0 <= percent <= 50 and (2 * float(percent)).is_integer()
        assert profile_mode in ('full', 'core-total')
    assert cases and len({tuple(case) for case in cases}) == len(cases)
    runner = Path(__file__).with_name('run_and_save.py').resolve()
    report = dict(revision=revision, attempt=attempt, results=[])
    with tempfile.TemporaryDirectory(prefix='ep16-profile-matrix-', dir=Path.cwd()) as temporary:
        request = Path(temporary) / 'args.json'
        for bs, percent, profile_mode in cases:
            request.write_text(json.dumps(dict(revision=revision, attempt=attempt, sizes=[bs],
                                               percent=percent, profile_mode=profile_mode)),
                               encoding='utf-8')
            run = subprocess.run([sys.executable, str(runner), '--args-file', str(request)],
                                 capture_output=True, timeout=1850)
            log = Path(f'ep16-bs{bs}-rdma{percent}-{profile_mode}-{attempt}-matrix.log')
            log.write_bytes(run.stdout + run.stderr)
            record = json.loads(run.stdout)
            assert record['revision'] == revision and record['percent'] == percent
            assert record['profile_mode'] == profile_mode
            row, = record['results']
            assert row['bs'] == bs
            row.update(profile_mode=profile_mode, percent=percent, trace_dir=record['trace_dir'])
            report['results'].append(row)
    print(json.dumps(report, separators=(',', ':')))
    return 0 if all(row['passed'] for row in report['results']) else 1


if __name__ == '__main__':
    raise SystemExit(main())
