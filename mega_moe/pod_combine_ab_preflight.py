#!/usr/bin/env python3
"""只读检查指定 EP64 容器与既有 Pod 占用，不启动计算任务。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_common import credentials, connect
from pod_ep64_status import probe


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    assert set(options) == {'controller', 'container'}
    assert options['container'] == 'deepep_test'
    (Path.cwd() / "urma-bench").mkdir(exist_ok=True)
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    hosts, _, _ = credentials()
    if options['controller'] not in hosts:
        print(json.dumps({'status': 'BLOCKED', 'reason': 'CONTROLLER_NOT_IN_LOCAL_INVENTORY',
                          'npu_work_started': False}))
        return 2
    index = hosts.index(options['controller'])
    source = Path(__file__).with_name('remote_combine_ab_preflight.py').read_text()
    with connect(index) as client:
        command = shlex.join(['timeout', '-k', '3', '80', 'python3', '-c', source,
                              options['container']])
        stdin, out, err = client.exec_command(command, timeout=90)
        stdin.close()
        raw, errors = out.read(24001), err.read(4097)
        code = out.channel.recv_exit_status()
        root = Path.cwd() / 'urma-bench/combine-ab'
        root.mkdir(parents=True, exist_ok=True)
        (root / 'preflight.stdout.json').write_bytes(raw)
        (root / 'preflight.stderr.log').write_bytes(errors)
        assert code == 0 and not errors and len(raw) <= 24000
        report = json.loads(raw)
    with ThreadPoolExecutor(max_workers=8) as pool:
        pods = list(pool.map(probe, range(8)))
    counts = {state: sum(row['cards'].count(state) for row in pods)
              for state in ('idle', 'busy', 'unknown')}
    print(json.dumps({'container': report, 'controller_host_index': index,
                      'counts': counts, 'pods': pods, 'npu_work_started': False}))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'FAIL', 'error_type': type(exc).__name__,
                          'npu_work_started': False}))
        raise SystemExit(2)
