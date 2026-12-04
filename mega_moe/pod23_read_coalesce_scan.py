#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""复用通过 Launch A/B 的产物，在 Pod 2、3 验证 READ 合包并扫描 K。"""
import argparse
import hashlib
import json
import logging
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

from pod23_dispatch_ub_ab import HOST, KERNEL, ROOT as AB_ROOT, RUNTIME
from pod23_read_one_wqe import INDICES
from pod23_write_reclaim import REVISION, ROOT as WRITE_ROOT, select_devices
from pod_common import connect, credentials
from pod_hccl_qualify import mpi_run
from pod_other_pair_read import OLD
from pod_pair13 import measure_read, saved_output
from pod_pair36_read import remote_json, scan_devices

ROOT = AB_ROOT.parent / 'pod23-read-coalesce-scan'
MODES = ('single', 'batch', 'coalesce')
CASES = [(13, 4, mode) for mode in MODES[1:]] + [(256, k, mode) for k in range(1, 5) for mode in MODES]


def upload_plans(clients):
    source = AB_ROOT.parent / REVISION / 'source-git/tools/urma_coalesce_bench/plan.py'
    plans = {}
    for rows, k, mode in CASES:
        name = f'read-{rows}-k{k}-{mode}.json'
        path = ROOT / name
        subprocess.run([sys.executable, str(source), '--pair-tokens', str(rows), '--direction', 'read',
                        '--k', str(k), '--aiv', '1', '--six-port', '0', '--submit', mode, '--output', str(path)],
                       check=True, capture_output=True, timeout=20)
        plans[name] = path.read_bytes()
    for client in clients:
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(20)
            for name, data in plans.items():
                remote = f'{RUNTIME}/{name}'
                try:
                    sftp.stat(remote)
                except FileNotFoundError:
                    with sftp.open(remote, 'wx') as stream:
                        stream.write(data)
    return {name: hashlib.sha256(data).hexdigest() for name, data in plans.items()}


def wait_for_write_completion():
    expected = {(rows, mode) for rows in (13, 17531) for mode in MODES}
    deadline = time.monotonic() + 300
    while True:
        try:
            cases = json.loads((WRITE_ROOT / 'results.json').read_text(encoding='utf-8'))
        except (FileNotFoundError, ValueError):
            cases = []
        if {(case['rows'], case['mode']) for case in cases if case['status'] == 'PASS'} == expected:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError('WRITE_COMPLETION_NOT_YET_CONFIRMED')
        time.sleep(min(5, remaining))


def wait_for_same_devices(clients, devices, occupancy):
    deadline = time.monotonic() + 30
    while True:
        occupancy[:] = [{'host_index': index, 'cards': scan_devices(client, (device,))}
                        for index, client, device in zip(INDICES, clients, devices)]
        if all(item['cards'][0]['state'] == 'idle' for item in occupancy):
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError('FIXED_SWEEP_DEVICES_NOT_IDLE')
        time.sleep(min(5, remaining))


def recover_cancelled_case(clients, label, plan_hash, devices):
    receipt = ROOT / (label + '-attempt.json')
    previous = json.loads(receipt.read_text(encoding='utf-8'))
    assert previous['host_indices'] == list(INDICES) and previous['devices'] == devices
    assert previous['revision'] == REVISION and previous['plan_sha256'] == plan_hash
    assert not (ROOT / (label + '-summary.json')).exists()
    probe = f'''import json,os,pathlib
plan = {f'{RUNTIME}/{label}.json'!r}.encode()
seen = set()
pid = os.getpid()
while pid > 1:
    seen.add(pid)
    status = pathlib.Path('/proc',str(pid),'status').read_text()
    pid = int(next(line.split()[1] for line in status.splitlines() if line.startswith('PPid:')))
matches = []
for entry in pathlib.Path('/proc').glob('[0-9]*'):
    try:
        pid = int(entry.name)
        if pid in seen or entry.stat().st_uid != os.geteuid():
            continue
        if plan in (entry/'cmdline').read_bytes():
            matches.append(pid)
    except (FileNotFoundError,ProcessLookupError,ValueError):
        continue
print(json.dumps({{'matching_processes':len(matches)}}))
'''
    deadline = time.monotonic() + 150
    while True:
        running = [remote_json(client, probe)['matching_processes'] for client in clients]
        if not any(running):
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError('CANCELLED_READ_PROCESSES_STILL_PRESENT')
        time.sleep(min(5, remaining))
    archive = ROOT / ('cancelled-' + label)
    if not archive.exists():
        archive.mkdir()
    for path in ROOT.glob(label + '-*.log'):
        target = archive / path.name
        assert not target.exists()
        path.rename(target)
    assert not (archive / receipt.name).exists()
    receipt.rename(archive / receipt.name)
    print(json.dumps({'cancelled_case': label, 'matching_processes': running, 'saved_cancelled_attempt': True}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(OLD / 'ssh-deps'))
    ROOT.mkdir(parents=True, exist_ok=True)
    clients, cases, occupancy = [], [], []
    stage, label = 'verified_read_runtime', ''
    try:
        saved = ROOT / 'results.json'
        if saved.is_file():
            cases = json.loads(saved.read_text(encoding='utf-8'))
        assert all(case['status'] == 'PASS' and case['revision'] == REVISION for case in cases)
        assert [(case['rows'], case['k'], case['submit']) for case in cases] == CASES[:len(cases)]
        attempts = {path.name for path in ROOT.glob('*-attempt.json')}
        passed_attempts = {case['case'] + '-attempt.json' for case in cases}
        assert passed_attempts <= attempts
        interrupted = args.get('cancelled_case')
        if attempts != passed_attempts:
            rows, k, mode = CASES[len(cases)]
            assert interrupted == f'read-{rows}-k{k}-{mode}'
            assert attempts - passed_attempts == {interrupted + '-attempt.json'}
        else:
            interrupted = None
        read, _ = json.loads((AB_ROOT / 'results.json').read_text(encoding='utf-8'))
        assert (read['revision'], read['status'], read['local_memory_kib']) == (REVISION, 'PASS', 128)
        assert read['host_indices'] == list(INDICES)
        build = json.loads((AB_ROOT.parent / REVISION / 'host0-build.stdout.json').read_text(encoding='utf-8'))
        hashes = build['builds'][0]['artifact_sha256']
        assert hashes[KERNEL] == read['kernel_sha256']
        hashes[f'{HOST}-ub128'] = hashes.pop(HOST)
        inventory, _, _ = credentials()
        hosts = [inventory[index] for index in INDICES]
        for index in INDICES:
            stage = f'connect_pod{index}'
            clients.append(connect(index))
        stage = 'prepare_and_verify_read_plans'
        plans = upload_plans(clients)
        expected = {**hashes, **plans}
        for client in clients:
            remote_json(client, f'''import hashlib,json,pathlib
root = pathlib.Path({RUNTIME!r})
for name,digest in {expected!r}.items():
    assert hashlib.sha256((root/name).read_bytes()).hexdigest() == digest
print(json.dumps({{'matched':True}}))
''')
        stage = 'wait_for_write'
        if args.get('write_terminal_confirmed') is not True:
            wait_for_write_completion()
        devices = cases[-1]['devices'] if cases else read['devices']
        sweep_devices_fixed = any(case['rows'] == 256 for case in cases)
        if interrupted:
            stage = 'confirm_cancelled_read_terminated'
            recover_cancelled_case(clients, interrupted, plans[interrupted + '.json'], devices)
        for index, (rows, k, mode) in enumerate(CASES[len(cases):], start=len(cases)):
            label = f'read-{rows}-k{k}-{mode}'
            port = 46000 + index
            stage = label + ':port'
            remote_json(clients[0], f"import json,socket; s=socket.socket(); s.bind(({hosts[0]!r},{port})); "
                        "s.close(); print(json.dumps({'port_available':True}))")
            stage = label + ':device_occupancy'
            if sweep_devices_fixed:
                wait_for_same_devices(clients, devices, occupancy)
            else:
                devices = select_devices(clients, devices, occupancy)
                sweep_devices_fixed = rows == 256
            placement = {'revision': REVISION, 'host_indices': INDICES, 'devices': devices,
                         'kernel_sha256': read['kernel_sha256'], 'plan_sha256': plans[label + '.json']}
            with (ROOT / (label + '-attempt.json')).open('x', encoding='utf-8') as stream:
                json.dump(placement, stream)
            warmups, repeats = (3, 5) if rows == 13 else (5, 20)
            stage = label + ':execute'
            shell = ('export LD_LIBRARY_PATH=' + shlex.quote(RUNTIME + '/lib') + ':"${LD_LIBRARY_PATH:-}"; '
                     'export TILEXR_COMM_ID=' + shlex.quote(f'{hosts[0]}:{port}') + '; '
                     'export URMA_BENCH_KERNEL=' + shlex.quote(f'{RUNTIME}/{KERNEL}') + '; '
                     f'export URMA_BENCH_WARMUP={warmups} URMA_BENCH_REPEAT={repeats} URMA_BENCH_ALIGN_START=0 '
                     'TILEXR_UDMA_ATTACH_EXISTING_RA=1; '
                     f'case "$PMI_RANK" in 0) export URMA_BENCH_DEVICE={devices[0]};; '
                     f'1) export URMA_BENCH_DEVICE={devices[1]};; *) exit 3;; esac; exec ' +
                     shlex.join([f'{RUNTIME}/{HOST}-ub128', f'{RUNTIME}/{label}.json']))
            mpi_run(clients, hosts, ['bash', '-c', shell], ROOT, label, 120, emit=False)
            stage = label + ':validate'
            case = {**measure_read(ROOT, label, rows, k, mode, repeats), **placement}
            cases.append(case)
            saved.write_text(json.dumps(cases), encoding='utf-8')
            print(json.dumps(case))
        return 0
    except Exception as exc:
        text = saved_output(ROOT, label) if label else ''
        report = {'status': 'FAIL', 'stage': stage, 'error_type': type(exc).__name__, 'completed_cases': len(cases),
                  'occupancy': occupancy, 'status_codes': re.findall(r'status=(-?\d+)', text)[-12:]}
        (ROOT / 'failure.json').write_text(json.dumps(report), encoding='utf-8')
        print(json.dumps(report))
        return 2
    finally:
        for client in clients:
            client.close()


if __name__ == '__main__':
    raise SystemExit(main())
