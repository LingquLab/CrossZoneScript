#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""复用验证过的 SIMT launch 配置，在同一条 SQ 上验证 WRITE 与回收。"""
import hashlib
import json
import logging
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

from pod23_dispatch_ub_ab import HOST, KERNEL, ROOT as AB_ROOT, RUNTIME, VARIANTS
from pod23_read_one_wqe import INDICES
from pod_common import connect, credentials
from pod_hccl_qualify import mpi_run
from pod_other_pair_read import OLD
from pod_pair13 import saved_output
from pod_pair36_read import remote_json, scan_devices

REVISION = VARIANTS[0][1]
ROOT = AB_ROOT.parent / 'pod23-write-reclaim'
REPEATS = 5


def validate_case(label, rows, mode):
    text = saved_output(ROOT, label)

    def records(name):
        return [json.loads(blob) for blob in re.findall(r'URMA_BENCH_' + name + r' (\{[^\n]+\})', text)]

    config, = records('CONFIG')
    samples, totals = records('SAMPLE'), records('TOTAL')
    groups = (rows + 3) // 4
    wqes = groups if mode == 'coalesce' else rows
    doorbells = rows if mode == 'single' else groups
    cqes = (rows + 1023) // 1024
    assert (config['direction'], config['submit'], config['k'], config['aiv'], config['ranks']) == ('write', mode, 4, 1, 2)
    assert config['clock_precision_ns'] is None
    assert len(samples) == 2 * REPEATS and len(totals) == REPEATS
    assert {(s['rank'], s['iteration']) for s in samples} == {(rank, i) for rank in (0, 1) for i in range(REPEATS)}
    assert {t['iteration'] for t in totals} == set(range(REPEATS))
    active = [s for s in samples if s['rows']]
    assert len(active) == REPEATS and all(s['rank'] == 1 for s in active)
    assert all(not s['aligned'] and s['startDeltaNs'] is None for s in samples)
    assert all((s['rows'], s['active_aiv'], s['wqes'], s['bb'], s['doorbells'], s['cqes'], s['payload_bytes']) ==
               (rows, 1, wqes, wqes, doorbells, cqes, rows * 10240) for s in active)
    assert all(t['cross_node_bytes'] == rows * 10240 and t['active_ranks'] == 1 for t in totals)
    return {'status': 'PASS', 'rows': rows, 'mode': mode, 'k': 4, 'wqes': wqes, 'doorbells': doorbells,
            'cqes': cqes, 'verified_rounds': REPEATS, 'payload_and_guard': 'PASS',
            'sampled_sq_bbs': REPEATS * wqes, 'clock_precision_ns': None}


def prepare_plans():
    source = AB_ROOT.parent / REVISION / 'source-git/tools/urma_coalesce_bench/plan.py'
    plans = {}
    for rows in (13, 17531):
        counts = ROOT / f'{rows}-counts.json'
        counts.write_text(json.dumps([[0, 0], [rows, 0]]), encoding='utf-8')
        for mode in ('single', 'batch', 'coalesce'):
            name = f'write-{rows}-k4-{mode}.json'
            path = ROOT / name
            subprocess.run([sys.executable, str(source), '--rank-counts', str(counts), '--ranks-per-node', '1',
                            '--direction', 'write', '--k', '4', '--submit', mode, '--output', str(path)],
                           check=True, capture_output=True, timeout=20)
            plans[(rows, mode)] = path
    return plans


def select_devices(clients, preferred, occupancy):
    deadline = time.monotonic() + 30
    while True:
        occupancy.clear()
        devices = []
        for index, client, device in zip(INDICES, clients, preferred):
            candidates = [device, *(other for other in range(4) if other != device)]
            rows = scan_devices(client, candidates)
            occupancy.append({'host_index': index, 'cards': rows})
            if rows[-1]['state'] == 'idle':
                devices.append(rows[-1]['device'])
        if len(devices) == 2:
            return devices
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError('NO_IDLE_CARD_PAIR')
        time.sleep(min(5, remaining))


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(OLD / 'ssh-deps'))
    ROOT.mkdir(parents=True, exist_ok=True)
    clients, cases, occupancy = [], [], []
    stage, label = 'existing_write_launch_records', ''
    try:
        assert not list(ROOT.glob('write-*-attempt.json'))
        stage = 'verified_read_runtime'
        read, _ = json.loads((AB_ROOT / 'results.json').read_text(encoding='utf-8'))
        assert (read['revision'], read['status'], read['local_memory_kib']) == (REVISION, 'PASS', 128)
        assert read['host_indices'] == list(INDICES)
        devices = read['devices']
        build = json.loads((AB_ROOT.parent / REVISION / 'host0-build.stdout.json').read_text(encoding='utf-8'))
        hashes = build['builds'][0]['artifact_sha256']
        assert hashes[KERNEL] == read['kernel_sha256']
        hashes[HOST + '-ub128'] = hashes.pop(HOST)
        stage = 'prepare_write_plans'
        plans = prepare_plans()
        inventory, _, _ = credentials()
        hosts = [inventory[index] for index in INDICES]
        for index in INDICES:
            stage = f'connect_pod{index}'
            clients.append(connect(index))
        for index, client in zip(INDICES, clients):
            stage = f'verify_runtime_and_plans_pod{index}'
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(20)
                for path in plans.values():
                    remote = f'{RUNTIME}/{path.name}'
                    try:
                        sftp.stat(remote)
                    except FileNotFoundError:
                        with sftp.open(remote, 'wx') as stream:
                            stream.write(path.read_bytes())
            expected = {**hashes, **{p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in plans.values()}}
            remote_json(client, f'''import hashlib,json,pathlib
root = pathlib.Path({RUNTIME!r})
for name,digest in {expected!r}.items():
    assert hashlib.sha256((root/name).read_bytes()).hexdigest() == digest
print(json.dumps({{'matched':True}}))
''')
        for index, ((rows, mode), plan) in enumerate(plans.items()):
            label = plan.stem
            port = 45960 + index
            stage = label + ':port'
            remote_json(clients[0], f"import json,socket; s=socket.socket(); s.bind(({hosts[0]!r},{port})); "
                        "s.close(); print(json.dumps({'port_available':True}))")
            stage = label + ':device_occupancy'
            devices = select_devices(clients, devices, occupancy)
            placement = {'host_indices': INDICES, 'devices': devices, 'revision': REVISION,
                         'kernel_sha256': read['kernel_sha256'], 'plan_sha256': hashlib.sha256(plan.read_bytes()).hexdigest()}
            with (ROOT / (label + '-attempt.json')).open('x', encoding='utf-8') as stream:
                json.dump(placement, stream)
            stage = label + ':execute'
            shell = ('export LD_LIBRARY_PATH=' + shlex.quote(RUNTIME + '/lib') + ':"${LD_LIBRARY_PATH:-}"; '
                     'export TILEXR_COMM_ID=' + shlex.quote(f'{hosts[0]}:{port}') + '; '
                     'export URMA_BENCH_KERNEL=' + shlex.quote(f'{RUNTIME}/{KERNEL}') + '; '
                     f'export URMA_BENCH_WARMUP=0 URMA_BENCH_REPEAT={REPEATS} URMA_BENCH_ALIGN_START=0 '
                     'TILEXR_UDMA_ATTACH_EXISTING_RA=1; '
                     f'case "$PMI_RANK" in 0) export URMA_BENCH_DEVICE={devices[0]};; '
                     f'1) export URMA_BENCH_DEVICE={devices[1]};; *) exit 3;; esac; exec ' +
                     shlex.join([f'{RUNTIME}/{HOST}-ub128', f'{RUNTIME}/{plan.name}']))
            mpi_run(clients, hosts, ['bash', '-c', shell], ROOT, label, 240, emit=False)
            stage = label + ':validate'
            case = validate_case(label, rows, mode)
            cases.append(case)
            (ROOT / 'results.json').write_text(json.dumps(cases), encoding='utf-8')
            print(json.dumps({**placement, **case}))
        return 0
    except Exception as exc:
        text = saved_output(ROOT, label) if label else ''
        report = {'status': 'FAIL', 'stage': stage, 'error_type': type(exc).__name__, 'completed_cases': cases,
                  'occupancy': occupancy,
                  'status_codes': re.findall(r'status=(-?\d+)', text)[-12:]}
        (ROOT / 'failure.json').write_text(json.dumps(report), encoding='utf-8')
        print(json.dumps(report))
        return 2
    finally:
        for client in clients:
            client.close()


if __name__ == '__main__':
    raise SystemExit(main())
