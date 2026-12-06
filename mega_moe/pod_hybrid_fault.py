#!/usr/bin/env python3
"""只读收集本次 hybrid 故障时间窗内的 plog、设备日志和 SDK 返回码定义。"""
import argparse
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_ep64_mte_read import connect_hosts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    assert options == {'task': 'pod-hybrid-short', 'iteration': 2,
                       'revision': '106802d713eb8eec19a603ec489d7c696dd74d3a'}
    receipt = json.loads((Path.cwd() / 'runs/pod-hybrid-short/2/execution/execution.json').read_text())
    receipt = receipt.get('execution', receipt)
    assert receipt['status'] == 'EXITED'
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    source = Path(__file__).with_name('remote_hybrid_fault.py').read_text()
    logging.disable(logging.CRITICAL)
    connected = {}
    try:
        client = connect_hosts(connected, (0,))[0]
        command = shlex.join(['timeout', '-k', '3', '60', 'python3', '-c', source,
                             str(receipt['started'] - 10), str(receipt['finished'] + 60)])
        stdin, stdout, stderr = client.exec_command(command, timeout=70)
        stdin.close()
        raw, errors = stdout.read(32769), stderr.read(4097)
        code = stdout.channel.recv_exit_status()
        root = Path.cwd() / 'urma-bench' / options['revision'] / 'pod-hybrid-short-skip0'
        (root / 'node0-fault.stdout.json').write_bytes(raw)
        (root / 'node0-fault.stderr.log').write_bytes(errors)
        assert code == 0 and not errors and len(raw) <= 32768
        report = json.loads(raw)
        print(json.dumps({'revision': options['revision'], 'read_only': True,
                          'npu_work_started': False, 'diagnostic': report}), flush=True)
        return 0
    finally:
        for client in connected.values():
            client.close()


if __name__ == '__main__':
    raise SystemExit(main())
