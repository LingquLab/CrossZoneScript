"""Execute one complete seven-size 16-card URMA experiment on the server."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys

from mesh16_helpers import release

REVISION = '2f4b8870dc202cc9c3dda3497801afe164796539'
ROOT = Path('/root/ubx-urma-bandwidth-' + REVISION[:12])
DEPS = Path('/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79')
COUNTS = (8, 16, 32, 64, 128, 256, 512)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('within_4p', 'same_zone_across_4p'))
    parser.add_argument('attempt', type=int)
    parser.add_argument('--tokens', type=int, nargs='+', choices=COUNTS, default=COUNTS)
    args = parser.parse_args()
    assert (ROOT/'build-status.txt').read_text().strip() == 'complete 0'
    destination = ROOT/f'mesh16-{args.mode}-{args.attempt}'
    assert not destination.exists(), 'prior test directory exists'
    destination.mkdir()
    source_root = Path('/root/ubx-urma-bandwidth-' + ('554a61b9e420' if args.mode == 'within_4p' else '397a33d9c9fe'))
    route = source_root/f'{args.mode}-rootinfo.json'
    assert route.is_file(), 'previously validated RootInfo unavailable'
    shutil.copyfile(route, destination/'rootinfo.json')
    os.environ['TILEXR_UDMA_ROOTINFO_PATH'] = str(destination/'rootinfo.json')
    os.environ['UBX_EP16_URMA_QP_ROUTE'] = 'topology' if args.mode == 'within_4p' else 'port_count:4'
    rows = []
    for tokens in args.tokens:
        cleanup = release(tuple(range(16)))
        (destination/f'tokens{tokens}-cleanup.json').write_text(json.dumps(cleanup))
        for port in range(18000, 45000, 400):
            try:
                for offset in (0, 20, 60, 100, 140, 200, 240):
                    with socket.socket() as probe:
                        probe.bind(('127.0.0.1', port + offset))
            except OSError:
                continue
            break
        else:
            raise RuntimeError('no free port set')
        output = destination/f'case{tokens}'
        command = [sys.executable, str(ROOT/'mesh16_controller.py'),
                   '--build', str(ROOT/'dispatch-build'), '--clock-install', str(DEPS/'clock-install'),
                   '--output', str(output), '--path', args.mode, '--tokens', str(tokens),
                   '--port', str(port), '--warmup', '10', '--measured', '50']
        with (destination/f'tokens{tokens}-controller.log').open('wb') as log:
            checked = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=580)
        assert checked.returncode == 0, f'tokens{tokens} controller failed'
        case = output/f'tokens{tokens}'
        summary = json.loads((case/'summary.json').read_bytes())
        assert summary['passed'] and summary['clock_aligned'] and summary['round_end_barrier']
        assert len(summary['devices']) == 16 and summary['active_qps_per_rank'] == 8
        assert summary['wqe_encoding'] == 'vector' and summary['directed_paths'] == 48
        assert summary['total_bytes_per_round'] == 48*tokens*4096
        assert len(list(case.glob('rank*.timings.jsonl'))) == 16
        trace = case/'first-hop.last.trace.json'
        assert trace.is_file()
        row = dict(tokens=tokens, passed=True, mean_us=summary['slowest_rank']['mean_us'],
                   p95_us=summary['slowest_rank']['p95_us'], total_GBps=summary['aggregate_effective_GBps'],
                   start_skew_us=summary['start_skew_us'],
                   wqe_to_doorbell_us=[value['wqe_to_doorbell']['mean_us'] for value in summary['per_rank'].values()],
                   doorbell_to_cqe_us=[value['doorbell_to_cqe']['mean_us'] for value in summary['per_rank'].values()],
                   trace=str(trace), trace_sha256=hashlib.sha256(trace.read_bytes()).hexdigest(), cleanup=cleanup,
                   cleanup_after_calibration=json.loads((case/'post-calibration-cleanup.json').read_bytes()))
        rows.append(row)
        (destination/'receipt.json').write_text(json.dumps(dict(revision=REVISION, path=args.mode, results=rows)))
    print(json.dumps(dict(revision=REVISION, path=args.mode, results=rows)))


if __name__ == '__main__':
    main()
