"""Run the requested EP16 sizes serially on the same 16 devices."""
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
    sizes = args['sizes']
    assert sizes and len(sizes) == len(set(sizes))
    assert all(size in (32, 64, 128, 256) for size in sizes)
    runner = Path(__file__).with_name('run.py')
    results = []
    failed = False
    with tempfile.TemporaryDirectory(prefix='ep16-sizes-', dir=Path.cwd()) as tmp:
        case_args = Path(tmp)/'args.json'
        for size in sizes:
            case_args.write_text(json.dumps(dict(revision=args['revision'], bs=size,
                attempt=args['attempt'], percent=args.get('percent', 50))), encoding='utf-8')
            proc = subprocess.run([sys.executable, str(runner), '--args-file', str(case_args)],
                capture_output=True, timeout=1520)
            row = json.loads(proc.stdout)
            row.pop('revision', None)
            if 'plan_us_mean_max' in row:
                row['rdma_plan_us_mean_max'] = row.pop('plan_us_mean_max')['rdma']
            row.update(bs=size, exit=proc.returncode)
            results.append(row)
            failed |= proc.returncode != 0
            if proc.returncode and row.get('build_status') != 'complete 0':
                break
    print(json.dumps(dict(revision=args['revision'], results=results), separators=(',', ':')))
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
