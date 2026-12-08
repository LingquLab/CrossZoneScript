"""Run the EP16 benchmarks and verify each trace copied to the green workstation."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from run import HOST, OPTIONS, SCP

HERE = Path(__file__).resolve().parent
DEST = Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')


def save_trace(row, destination, log):
    selection = row['mode'] if 'mode' in row else row['percent']
    profile_mode = row.get('profile_mode', 'full')
    suffix = '-core-total' if profile_mode == 'core-total' else ''
    expected = (rf'/root/ubx-ep16-hybrid-[a-f0-9]{{12}}{suffix}/'
                rf'bs{row["bs"]}-{profile_mode}-rdma{re.escape(str(selection))}-\d+/dispatch\.last\.trace\.json')
    assert re.fullmatch(expected, row['trace'])
    target = destination / f"bs{row['bs']}-rdma{selection}.last.trace.json"
    partial = target.with_suffix('.part')
    with log.open('ab') as output:
        subprocess.run([SCP, *OPTIONS, f"{HOST}:{row['trace']}", str(partial)],
                       stdout=output, stderr=output, timeout=180, check=True)
    payload = partial.read_bytes()
    assert hashlib.sha256(payload).hexdigest() == row['trace_sha']
    partial.replace(target)
    row['trace_bytes'] = len(payload)
    row.pop('trace')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision = args['revision']
    assert re.fullmatch('[a-f0-9]{40}', revision)
    sizes = args['sizes']
    attempt = args['attempt']
    mode = args.get('mode')
    if mode is not None:
        assert mode == 'bound-peer'
        traffic = {'mode': mode}
    else:
        percent = args.get('percent', 25)
        assert type(percent) in (int, float) and 0 <= percent <= 50 and (2 * float(percent)).is_integer()
        traffic = {'percent': percent}
    selection = next(iter(traffic.values()))
    assert sizes and len(sizes) == len(set(sizes)) and set(sizes) <= {32, 64, 128, 256, 512}
    assert isinstance(attempt, int) and 1 <= attempt <= 99
    profile_mode = args.get('profile_mode', 'full')
    assert profile_mode in ('full', 'core-total')
    destination = DEST / revision[:7]
    if profile_mode == 'core-total':
        destination /= profile_mode
    if args.get('archive_attempt', False):
        destination /= f'attempt-{attempt}'
    destination.mkdir(parents=True, exist_ok=True)
    receipt = destination / f'rdma{selection}-attempt-{attempt}.json'
    report = dict(revision=revision, trace_dir=str(destination), profile_mode=profile_mode,
                  results=[], **traffic)
    with tempfile.TemporaryDirectory(prefix='ep16-sizes-', dir=Path.cwd()) as temporary:
        request = Path(temporary) / 'case.json'
        for size in sizes:
            request.write_text(json.dumps(dict(revision=revision, bs=size, attempt=attempt,
                settle_seconds=2, profile_mode=profile_mode, **traffic)), encoding='utf-8')
            proc = subprocess.run([sys.executable, str(HERE / 'run.py'), '--args-file', str(request)],
                capture_output=True, timeout=1850)
            log = Path.cwd() / f'ep16-rdma{selection}-bs{size}-{attempt}-suite.log'
            log.write_bytes(proc.stdout + proc.stderr)
            if proc.returncode:
                evidence = json.loads(proc.stdout)
                row = dict(bs=size, passed=False, exit=proc.returncode,
                           build_status=evidence.get('build_status'), ssh_exit=evidence.get('ssh_exit'),
                           cleanup=evidence.get('cleanup', {}), phase=evidence.get('blocked_phase'),
                           worker_codes=evidence.get('worker_codes', {}),
                           warmup_progress=evidence.get('warmup_progress'))
            else:
                row = json.loads(proc.stdout)
                assert row.pop('revision') == revision and all(row[k] == v for k, v in traffic.items())
                assert row.get('profile_mode', 'full') == profile_mode
                if selection == 0 and profile_mode == 'full':
                    assert row['rdma_aivs'] == 0 and row['mem_send_us']['aivs'] == 384
                    phases = row['timing_mean_max_us'].keys()
                    assert 'source_plan_compute' in phases
                    assert 'relay_bitmap_wait' in phases or {'relay_plan_compute', 'relay_route_wait'} <= phases
                save_trace(row, destination, log)
                row['passed'] = True
            report['results'].append(row)
            receipt.write_text(json.dumps(report, separators=(',', ':')), encoding='utf-8')
            if not row['passed'] and row['build_status'] != 'complete 0':
                break
    print(json.dumps(report, separators=(',', ':')))
    return 0 if len(report['results']) == len(sizes) and all(row['passed'] for row in report['results']) else 1


if __name__ == '__main__':
    raise SystemExit(main())
