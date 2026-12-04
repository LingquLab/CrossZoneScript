#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""构建固定的单 WQE 探针，在 Pod 2、3 上验证生产 UDMA READ helper。"""
import hashlib
import json
import logging
from pathlib import Path
import re
import shlex
import subprocess
import sys

from pod_common import connect, credentials
from pod_deploy_build import main as build
from pod_hccl_qualify import mpi_run
from pod_other_pair_read import ARTIFACTS, OLD, stage_runtime
from pod_pair13 import measure_read, saved_output
from pod_pair36_read import remote_json, scan_devices

REVISION = "056e15a3068d82c6420aed2a9b98d2000ce22c88"
TREE = "f1e5685e9de66bf30d6effdcea1cfa60fa549c48"
ROOT = Path.cwd() / "urma-bench" / REVISION
BUILD = "/tmp/mega-moe-5735f1d7-pod23-one-wqe-build"
RUNTIME = "/tmp/mega-moe-5735f1d7-pod23-one-wqe-run"
PLAN = "read-1-k1-single.json"
LABEL = "pod23-read-one-wqe"
INDICES = (2, 3)


def collect_artifacts(client, *, revision=REVISION, tree=TREE, directory=BUILD):
    root = Path.cwd() / 'urma-bench' / revision
    summary = json.loads((root / 'host0-build.stdout.json').read_text(encoding='utf-8'))
    assert (summary['revision'], summary['tree'], summary['status']) == (revision, tree, 'PASS')
    report, = summary['builds']
    assert report['revision'] == revision and report['profile'] == 'OFF' and report['runtime_link_check']
    hashes = report['artifact_sha256']
    assert set(hashes) == set(ARTIFACTS)
    files = {}
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(30)
        for name in ARTIFACTS:
            with sftp.open(f'{directory}/install-off/{name}', 'rb') as stream:
                data = stream.read(32 * 1024 * 1024)
            assert hashlib.sha256(data).hexdigest() == hashes[name]
            files[name] = data
    return files


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(OLD / 'ssh-deps'))
    ROOT.mkdir(parents=True, exist_ok=True)
    receipt = ROOT / (LABEL + '-attempt.json')
    stage = 'existing_launch_record'
    clients, devices, occupancy = [], [], []
    try:
        assert not receipt.exists()
        stage = 'build_on_pod2'
        assert build(INDICES[0], revision=REVISION, tree=TREE, remote=BUILD,
                     branch='codex/mega-moe-urma-single-wqe-probe') == 0
        stage = 'connect_pods'
        inventory, _, _ = credentials()
        hosts = [inventory[index] for index in INDICES]
        for index in INDICES:
            clients.append(connect(index))
        stage = 'verify_runtime_artifacts_and_plan'
        files = collect_artifacts(clients[0])
        path = ROOT / PLAN
        subprocess.run([sys.executable, str(ROOT / 'source-git/tools/urma_coalesce_bench/plan.py'),
                        '--pair-tokens', '1', '--direction', 'read', '--k', '1', '--aiv', '1',
                        '--six-port', '0', '--submit', 'single', '--output', str(path)],
                       capture_output=True, check=True, timeout=20)
        files[PLAN] = path.read_bytes()
        for index, client in zip(INDICES, clients):
            stage = f'deploy_runtime_pod{index}'
            stage_runtime(client, files, RUNTIME)
        port = 45952
        stage = 'bootstrap_port'
        remote_json(clients[0], f"import json,socket; sock=socket.socket(); sock.bind(({hosts[0]!r},{port})); "
                    "sock.close(); print(json.dumps({'port_available':True}))")
        stage = 'confirm_idle_pair'
        for index, client in zip(INDICES, clients):
            observations = scan_devices(client, range(4))
            occupancy.append({'host_index': index, 'cards': observations})
            assert observations[-1]['state'] == 'idle'
            devices.append(observations[-1]['device'])
        placement = {'revision': REVISION, 'host_indices': INDICES, 'devices': devices,
                     'plan_sha256': hashlib.sha256(files[PLAN]).hexdigest()}
        with receipt.open('x', encoding='utf-8') as stream:
            json.dump(placement, stream)
        print(json.dumps(placement))
        stage = 'read_execute'
        shell = ('export LD_LIBRARY_PATH=' + shlex.quote(RUNTIME + '/lib') + ':"${LD_LIBRARY_PATH:-}"; '
                 'export TILEXR_COMM_ID=' + shlex.quote(f'{hosts[0]}:{port}') + '; '
                 'export URMA_BENCH_WARMUP=0 URMA_BENCH_REPEAT=1 URMA_BENCH_ALIGN_START=0 '
                 'TILEXR_UDMA_ATTACH_EXISTING_RA=1; '
                 f'case "$PMI_RANK" in 0) export URMA_BENCH_DEVICE={devices[0]};; '
                 f'1) export URMA_BENCH_DEVICE={devices[1]};; *) exit 3;; esac; exec ' +
                 shlex.join([RUNTIME + '/bin/tilexr_urma_coalesce', RUNTIME + '/' + PLAN]))
        mpi_run(clients, hosts, ['bash', '-c', shell], ROOT, LABEL, 150, emit=False)
        stage = 'read_validate'
        result = {**measure_read(ROOT, LABEL, 1, 1, 'single', 1), **placement, 'payload_bytes': 5280}
        (ROOT / (LABEL + '-result.json')).write_text(json.dumps(result), encoding='utf-8')
        print(json.dumps(result))
        return 0
    except Exception as exc:
        log = saved_output(ROOT, LABEL) if stage in ('read_execute', 'read_validate') else ''
        result = {'status': 'FAIL', 'stage': stage, 'error_type': type(exc).__name__, 'revision': REVISION,
                  'host_indices': INDICES, 'devices': devices, 'occupancy': occupancy,
                  'status_codes': re.findall(r'status=(-?\d+)', log)[-12:]}
        (ROOT / (LABEL + '-failure.json')).write_text(json.dumps(result), encoding='utf-8')
        print(json.dumps(result))
        return 2
    finally:
        for client in clients:
            client.close()


if __name__ == '__main__':
    raise SystemExit(main())
