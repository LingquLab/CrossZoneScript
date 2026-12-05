#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""复用固定 wheel，在新目录用动态 HCCL NPU 端口重跑同一个 WRITE 用例。"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
from pathlib import Path
import sys
from run_functional import launch
from build_via_bridge import REVISION, HOST, CONTAINER
from deploy_run import connect_recovery
from pod_common import credentials

ATTEMPT = 'write-port-auto-1'


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8' / 'urma-bench' / 'ssh-deps'))
    base = Path.cwd() / 'deep-urma-functional' / REVISION
    root = base / ATTEMPT
    root.mkdir(exist_ok=True)
    report = {'revision': REVISION, 'status': 'FAIL', 'attempt': ATTEMPT,
              'scope': 'EP16 WRITE BS32 H5120 K1 flat64p 16x4', 'nodes': []}
    clients = []
    stage = 'previous_evidence'
    try:
        build = json.loads((base / 'container-build-result.json').read_text())
        previous = json.loads((base / 'write-k1-result.json').read_text())
        assert build['status'] == 'PASS' and build['build']['revision'] == REVISION
        assert previous['status'] == 'FAIL' and len(previous['nodes']) == 2
        assert all(row['execution']['exit_code'] == 1 for row in previous['nodes'])
        wheel = build['build']['wheel_name']
        digest = build['build']['wheel_sha256']
        runner = base / 'runner.py'
        runner_digest = hashlib.sha256(runner.read_bytes()).hexdigest()
        assert runner_digest == '09af8c0f07a94109bd56991dadf1f43246aa27f6873521cc5fbc96f661b94d60'
        stage = 'claim'
        with (root / 'attempt.json').open('x') as handle:
            json.dump({'revision': REVISION, 'auto_npu_port': True}, handle)
        manifest = {'revision': REVISION, 'wheel': '../' + wheel,
                    'files': {'../' + wheel: digest, 'runner.py': runner_digest},
                    'python_root': CONTAINER + '/python', 'auto_npu_port': True, 'master_port': 32550}
        manifest_path = root / 'functional-manifest.json'
        manifest_path.write_text(json.dumps(manifest))
        stage = 'deploy'
        for node in (0, 1):
            client = connect_recovery(node, [])
            clients.append(client)
            with client.open_sftp() as sftp:
                sftp.get_channel().settimeout(90)
                target = HOST + '/' + ATTEMPT
                sftp.mkdir(target, mode=0o700)
                sftp.put(str(runner), target + '/runner.py')
                sftp.put(str(manifest_path), target + '/functional-manifest.json')
                sftp.put(str(Path(__file__).with_name('functional_node.py')), target + '/functional_node.py')
        stage = 'run'
        master = credentials()[0][0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(launch, node, client, master, root, CONTAINER + '/' + ATTEMPT)
                       for node, client in enumerate(clients)]
            report['nodes'] = [future.result() for future in futures]
        if all(row['status'] == 'PASS' for row in report['nodes']):
            report['status'] = 'PASS'
    except Exception as exc:
        report.update(stage=stage, error_type=type(exc).__name__)
    finally:
        for client in clients:
            client.close()
    (root / 'write-k1-result.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report), flush=True)
    return 0 if report['status'] == 'PASS' else 2


if __name__ == '__main__':
    raise SystemExit(main())
