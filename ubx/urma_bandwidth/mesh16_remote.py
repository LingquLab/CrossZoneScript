"""Execute one complete seven-size 16-card MEM/URMA experiment on the server."""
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

REVISION = '7d20bf727829e73b83259c96dd952435121b5a45'
ROOT = Path('/root/ubx-urma-bandwidth-' + REVISION[:12])
DEPS = Path('/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79')
COUNTS = (8, 16, 32, 64, 128, 256, 512)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('within_4p', 'same_zone_across_4p'))
    parser.add_argument('attempt', type=int)
    parser.add_argument('--backend', choices=('mem', 'urma'), default='urma')
    parser.add_argument('--token-bytes', type=int, choices=(4096, 4608), default=4096)
    parser.add_argument('--tokens', type=int, nargs='+', choices=COUNTS, default=COUNTS)
    args = parser.parse_args()
    assert (ROOT/'build-status.txt').read_text().strip() == 'complete 0'
    destination = ROOT/f'mesh16-{args.backend}-{args.mode}-packet{args.token_bytes}-{args.attempt}'
    assert not destination.exists(), 'prior test directory exists'
    destination.mkdir()
    if args.backend == 'urma':
        source_root = Path('/root/ubx-urma-bandwidth-' + ('554a61b9e420' if args.mode == 'within_4p' else '397a33d9c9fe'))
        route = source_root/f'{args.mode}-rootinfo.json'
        assert route.is_file(), 'previously validated RootInfo unavailable'
        shutil.copyfile(route, destination/'rootinfo.json')
        os.environ['TILEXR_UDMA_ROOTINFO_PATH'] = str(destination/'rootinfo.json')
        os.environ['UBX_EP16_URMA_QP_ROUTE'] = 'topology' if args.mode == 'within_4p' else 'port_count:4'
    phase = destination/'phase.txt'
    rows = []
    for tokens in args.tokens:
        phase.write_text(f'tokens{tokens}: cleanup')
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
                   '--port', str(port), '--warmup', '10', '--measured', '50',
                   '--backend', args.backend, '--token-bytes', str(args.token_bytes)]
        phase.write_text(f'tokens{tokens}: calibration and workers')
        with (destination/f'tokens{tokens}-controller.log').open('wb') as log:
            checked = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=580)
        if checked.returncode != 0:
            failed_case = (output if args.token_bytes == 4096 else output/f'packet{args.token_bytes}')/f'tokens{tokens}'
            # 仅校准阶段的 507033 允许重新启动，发送 worker 已启动时不自动重试。
            clock_logs = list((failed_case/'clock-calibration').glob('*.log'))
            unavailable = sum('set device: 507033' in p.read_text(errors='replace') for p in clock_logs)
            if unavailable and not list(failed_case.glob('rank*.log')):
                print(json.dumps(dict(clock_retryable=True, startup_code=507033, affected=unavailable)),flush=True)
        assert checked.returncode == 0, f'tokens{tokens} controller failed: exit {checked.returncode}'
        phase.write_text(f'tokens{tokens}: validate')
        case = (output if args.token_bytes == 4096 else output/f'packet{args.token_bytes}')/f'tokens{tokens}'
        summary = json.loads((case/'summary.json').read_bytes())
        assert summary['passed'] and summary['clock_aligned'] and summary['round_end_barrier']
        assert summary['devices'] == list(range(16)) and summary['backend'] == args.backend
        assert summary['token_bytes'] == args.token_bytes and summary['directed_paths'] == 48
        assert (summary['warmup'], summary['measured'], summary['tokens_per_peer']) == (10, 50, tokens)
        assert summary['total_bytes_per_round'] == 48*tokens*args.token_bytes
        expected_groups = ([[base+lane for lane in range(4)] for base in (0,4,8,12)]
                           if args.mode == 'within_4p' else [[lane+step*4 for step in range(4)] for lane in range(4)])
        assert summary['peer_groups'] == expected_groups
        if args.backend == 'urma':
            assert summary['active_qps_per_rank'] == 8 and summary['wqe_encoding'] == 'vector'
        else:
            assert summary['forwarders_per_rank'] == 3*min(tokens,12)
        assert len(list(case.glob('rank*.timings.jsonl'))) == 16
        trace = case/'first-hop.last.trace.json'
        assert trace.is_file()
        # 最后一轮按实际包大小核验 48 条路径，避免错误配置或截断 trace 混入性能表。
        events = json.loads(trace.read_bytes())['traceEvents']
        targets = {rank:set(group)-{rank} for group in expected_groups for rank in group}
        lanes = {}
        send_event = 'Doorbell to last CQE' if args.backend == 'urma' else 'MTE3 send'
        for event in events:
            if event.get('ph') != 'X':
                continue
            assert event['dur'] > 0 and event['args']['round'] == 59
            assert event['args']['token_bytes'] == args.token_bytes
            if event['name'] != send_event:
                continue
            rank = event['pid']
            peer, = event['args']['target_devices']
            assert peer in targets[rank]
            lanes[rank,peer] = lanes.get((rank,peer),0)+event['args']['bytes']
        assert len(lanes) == 48 and set(lanes.values()) == {tokens*args.token_bytes}
        row = dict(tokens=tokens, token_bytes=args.token_bytes, backend=args.backend, passed=True, mean_us=summary['slowest_rank']['mean_us'],
                   p95_us=summary['slowest_rank']['p95_us'], total_GBps=summary['aggregate_effective_GBps'],
                   start_skew_us=summary['start_skew_us'],
                   forwarders_per_rank=summary['forwarders_per_rank'],
                   trace=str(trace), trace_sha256=hashlib.sha256(trace.read_bytes()).hexdigest(), cleanup=cleanup,
                   cleanup_after_calibration=json.loads((case/'post-calibration-cleanup.json').read_bytes()))
        if args.backend == 'urma':
            row.update(wqe_to_doorbell_us=[value['wqe_to_doorbell']['mean_us'] for value in summary['per_rank'].values()],
                       doorbell_to_cqe_us=[value['doorbell_to_cqe']['mean_us'] for value in summary['per_rank'].values()])
        rows.append(row)
        (destination/'receipt.json').write_text(json.dumps(dict(revision=REVISION, path=args.mode, backend=args.backend, token_bytes=args.token_bytes, results=rows)))
    phase.write_text('complete')
    print(json.dumps(dict(revision=REVISION, path=args.mode, backend=args.backend, token_bytes=args.token_bytes, results=rows)))


if __name__ == '__main__':
    try:
        main()
    except BaseException:
        # 保留远端异常，即使 SSH 连接断开也能在下一次诊断中读取。
        import traceback
        with (ROOT/'mesh16-driver-last-error.log').open('w') as log:
            traceback.print_exc(file=log)
        raise
