"""Supplement two historical four-peer-group MEM measurements at 512 tokens."""
import argparse
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
from mesh16_helpers import release

ROOT = Path('/root/ubx-mem512-5a53ef3e4ee6')
DEPS = Path('/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79')
GROUPS = {
    'mesh_4x4p': [[base+i for i in range(4)] for base in (0,4,8,12)],
    'mesh_2x8p': [[lane+i for i in (0,4,8,12)] for lane in range(4)],
}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('attempt', type=int)
    args = parser.parse_args()
    assert args.attempt > 0
    assert (ROOT/'build-status.txt').read_text().strip() == 'complete 0'
    destination = ROOT/f'run-{args.attempt}'
    assert not destination.exists(), 'prior execution directory exists'
    destination.mkdir()
    rows = []
    for mode, groups in GROUPS.items():
        cleanup = release(tuple(range(16)))
        (destination/f'{mode}-cleanup.json').write_text(json.dumps(cleanup))
        for port in range(17000, 47000, 800):
            try:
                for offset in (0,20,30,40,60,70,80,81):
                    with socket.socket() as probe: probe.bind(('127.0.0.1',port+offset))
            except OSError: continue
            break
        else: raise RuntimeError('no free port set')
        output = destination/mode
        command = [sys.executable, str(ROOT/'controller.py'), '--mesh16', '--path', mode,
                   '--build', str(ROOT/'dispatch-build'), '--clock-install', str(DEPS/'clock-install'),
                   '--output', str(output), '--port', str(port), '--warmup','10','--measured','50']
        with (destination/f'{mode}-controller.log').open('wb') as log:
            checked = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=580)
        assert checked.returncode == 0, f'{mode} controller failed; inspect saved log'
        case = output/mode/'tokens512'
        summary = json.loads((case/'summary.json').read_bytes())
        assert summary['passed'] and summary['backend'] == 'mem'
        assert summary['clock_aligned'] and summary['round_end_barrier']
        assert summary['devices'] == list(range(16)) and summary['peer_groups'] == groups
        assert summary['forwarders_per_rank'] == 36 and summary['cores_per_target'] == 12
        assert (summary['warmup'],summary['measured'],summary['tokens_per_peer']) == (10,50,512)
        assert summary['directed_paths'] == 48 and summary['total_bytes_per_round'] == 100663296
        trace = case/'first-hop.last.trace.json'
        events = json.loads(trace.read_bytes())['traceEvents']
        targets = {rank: set(group)-{rank} for group in groups for rank in group}
        lanes = {}
        active = 0
        for event in events:
            if event['ph'] != 'X': continue
            assert event['name'] == 'MTE3 send' and event['dur'] > 0
            rank = event['pid']
            peer, = event['args']['target_devices']
            assert event['args']['round'] == 59 and peer in targets[rank]
            lanes[rank,peer] = lanes.get((rank,peer),0)+event['args']['bytes']
            active += 1
        assert len(lanes) == 48 and set(lanes.values()) == {512*4096} and active == 576
        row = dict(path='within_4p' if mode == 'mesh_4x4p' else 'same_zone_across_4p',
                   tokens=512, passed=True, mean_us=summary['slowest_rank']['mean_us'],
                   p95_us=summary['slowest_rank']['p95_us'], total_GBps=summary['aggregate_effective_GBps'],
                   start_skew_us=summary['start_skew_us'],forwarders_per_rank=36,active_aivs=active,
                   cleanup=cleanup, cleanup_after_calibration=json.loads((output/mode/'post-calibration-cleanup.json').read_bytes()),
                   trace=str(trace),trace_sha256=hashlib.sha256(trace.read_bytes()).hexdigest())
        rows.append(row)
        (destination/'receipt.json').write_text(json.dumps(dict(baseline_revision='5a53ef3e4ee6beb1b1687a7605415e757bc22afd',host_limit_patch='four-rank-512',results=rows)))
    print((destination/'receipt.json').read_text())

if __name__ == '__main__': main()
