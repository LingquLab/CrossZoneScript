#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""在 Pod 2、3 上用同一份 64 组 kernel 对照两种 SIMT launch 配置。"""
import hashlib
import json
import logging
from pathlib import Path
import re
import shlex
import subprocess
import sys

from pod23_read_one_wqe import INDICES, collect_artifacts
from pod_common import connect, credentials
from pod_deploy_build import main as build
from pod_hccl_qualify import mpi_run
from pod_other_pair_read import OLD, stage_runtime
from pod_pair13 import measure_read, saved_output
from pod_pair36_read import remote_json, scan_devices

VARIANTS = (
    (128, '67cab53c20a7e7430ed7249f84b2b65f03b338c7', 'b03c33c41537a34c893dca191ffa560736f53e4d', 'codex/mega-moe-read-simt-ub'),
    (0, '593405e7d00af4df931402c1993db5e94c32cd08', 'f28dd494271d82bf5d614aa4637a9476afb3f38b', 'codex/mega-moe-read-tile64-probe'),
)
ROOT = Path.cwd() / 'urma-bench' / 'pod23-dispatch-ub-ab'
RUNTIME = '/tmp/mega-moe-5735f1d7-pod23-dispatch-ub-ab'
KERNEL = 'lib/tilexr/kernels/tilexr_urma_coalesce.o'
HOST = 'bin/tilexr_urma_coalesce'
PLAN = 'read-13-k4-single.json'


def run_variant(clients, hosts, devices, ub, revision, kernel_hash, plan_hash):
    label = f'read13-ub{ub}'
    port = 45954 if ub == 128 else 45956
    for client, device in zip(clients, devices):
        observed, = scan_devices(client, (device,))
        assert observed['state'] == 'idle'
    remote_json(clients[0], f"import json,socket; sock=socket.socket(); sock.bind(({hosts[0]!r},{port})); "
                "sock.close(); print(json.dumps({'port_available':True}))")
    placement = {'local_memory_kib': ub, 'revision': revision, 'kernel_sha256': kernel_hash, 'plan_sha256': plan_hash,
                 'host_indices': INDICES, 'devices': devices}
    with (ROOT / (label + '-attempt.json')).open('x', encoding='utf-8') as stream:
        json.dump(placement, stream)
    shell = ('export LD_LIBRARY_PATH=' + shlex.quote(RUNTIME + '/lib') + ':"${LD_LIBRARY_PATH:-}"; '
             'export TILEXR_COMM_ID=' + shlex.quote(f'{hosts[0]}:{port}') + '; '
             'export URMA_BENCH_KERNEL=' + shlex.quote(f'{RUNTIME}/{KERNEL}') + '; '
             'export URMA_BENCH_WARMUP=3 URMA_BENCH_REPEAT=5 URMA_BENCH_ALIGN_START=0 '
             'TILEXR_UDMA_ATTACH_EXISTING_RA=1; '
             f'case "$PMI_RANK" in 0) export URMA_BENCH_DEVICE={devices[0]};; '
             f'1) export URMA_BENCH_DEVICE={devices[1]};; *) exit 3;; esac; exec ' +
             shlex.join([f'{RUNTIME}/{HOST}-ub{ub}', f'{RUNTIME}/{PLAN}']))
    try:
        mpi_run(clients, hosts, ['bash', '-c', shell], ROOT, label, 150, emit=False)
    except AssertionError:
        record = json.loads((ROOT / (label + '-summary.json')).read_text(encoding='utf-8'))
        assert record['terminated'] and record['launch_complete'] and not record['errors']
        log = saved_output(ROOT, label)
        codes = [int(code) for code in re.findall(r'status=(-?\d+)', log)[-12:]]
        assert re.search(r'\[1\].*wait for all AIV queues status=507035', log), codes
        return {**placement, 'status': 'FAIL', 'stage': 'stream_sync', 'status_codes': codes,
                'rank1_aiv_sync_error': 507035, 'samples_emitted': log.count('URMA_BENCH_SAMPLE ')}
    return {**measure_read(ROOT, label, 13, 4, 'single', 5), **placement}


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(OLD / 'ssh-deps'))
    ROOT.mkdir(parents=True, exist_ok=True)
    clients, results = [], []
    stage = 'existing_launch_records'
    try:
        assert not list(ROOT.glob('*-attempt.json'))
        inventory, _, _ = credentials()
        hosts = [inventory[index] for index in INDICES]
        for ub, revision, tree, branch in VARIANTS:
            directory = RUNTIME + f'-build{ub}'
            stage = f'build_ub{ub}'
            assert build(INDICES[0], revision=revision, tree=tree, remote=directory, branch=branch) == 0
        stage = 'connect_pods'
        for index in INDICES:
            clients.append(connect(index))
        stage = 'assemble_shared_runtime'
        variants = {}
        for ub, revision, tree, _ in VARIANTS:
            variants[ub] = collect_artifacts(clients[0], revision=revision, tree=tree, directory=RUNTIME + f'-build{ub}')
        files = variants[128].copy()
        for ub in (128, 0):
            files[f'{HOST}-ub{ub}'] = variants[ub][HOST]
        del files[HOST]
        assert files[f'{HOST}-ub128'] != files[f'{HOST}-ub0']
        plan_path = ROOT / PLAN
        source = ROOT.parent / VARIANTS[0][1] / 'source-git/tools/urma_coalesce_bench/plan.py'
        subprocess.run([sys.executable, str(source), '--pair-tokens', '13', '--direction', 'read', '--k', '4',
                        '--aiv', '1', '--six-port', '0', '--submit', 'single', '--output', str(plan_path)],
                       capture_output=True, check=True, timeout=20)
        files[PLAN] = plan_path.read_bytes()
        kernel_hash = hashlib.sha256(files[KERNEL]).hexdigest()
        plan_hash = hashlib.sha256(files[PLAN]).hexdigest()
        for index, client in zip(INDICES, clients):
            stage = f'deploy_pod{index}'
            stage_runtime(client, files, RUNTIME)
        stage = 'choose_same_devices'
        devices = []
        for client in clients:
            selected = scan_devices(client, range(4))[-1]
            assert selected['state'] == 'idle'
            devices.append(selected['device'])
        for ub, revision, _, _ in VARIANTS:
            stage = f'read13_ub{ub}'
            case = run_variant(clients, hosts, devices, ub, revision, kernel_hash, plan_hash)
            results.append(case)
            (ROOT / 'results.json').write_text(json.dumps(results), encoding='utf-8')
            print(json.dumps(case))
        return 0 if results[0]['status'] == 'PASS' else 2
    except Exception as exc:
        result = {'status': 'FAIL', 'stage': stage, 'error_type': type(exc).__name__, 'completed_cases': results}
        (ROOT / 'failure.json').write_text(json.dumps(result), encoding='utf-8')
        print(json.dumps(result))
        return 2
    finally:
        for client in clients:
            client.close()


if __name__ == '__main__':
    raise SystemExit(main())
