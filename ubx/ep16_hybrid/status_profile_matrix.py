"""Collect the saved state of a serial EP16 profile matrix."""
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
    status_script = Path(__file__).with_name('directed_qp_status.py').resolve()
    results = []
    with tempfile.TemporaryDirectory(prefix='ep16-status-', dir=Path.cwd()) as temporary:
        request = Path(temporary) / 'args.json'
        for bs, percent, profile_mode in args['cases']:
            request.write_text(json.dumps(dict(revision=args['revision'], attempt=args['attempt'],
                sizes=[bs], percent=percent, profile_mode=profile_mode)), encoding='utf-8')
            result = subprocess.run([sys.executable, str(status_script), '--args-file', str(request)],
                                    capture_output=True, timeout=60)
            if result.returncode != 0:
                results.append(dict(bs=bs, percent=percent, profile_mode=profile_mode,
                                    status_exit=result.returncode))
                continue
            row = json.loads(result.stdout)
            results.append(dict(bs=bs, percent=percent, profile_mode=profile_mode, **row))
    print(json.dumps(dict(revision=args['revision'], attempt=args['attempt'], cases=results),
                     separators=(',', ':')))


if __name__ == '__main__':
    main()
