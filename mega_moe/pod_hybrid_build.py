#!/usr/bin/env python3
"""只构建固定混合 Dispatch 版本和运行归档，不占用 NPU 或启动实机用例。"""
import argparse
import json
import logging
from pathlib import Path
import sys

from pod_deploy_build import main as build
from pod_ep64_mte_read import connect_hosts
from pod_hybrid_dispatch import BRANCH, REVISION, TREE


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    options = json.loads(parser.parse_args().args_file.read_text())
    assert (options['revision'], options['tree'], options['branch']) == (REVISION, TREE, BRANCH)
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8'
    sys.path.insert(0, str(old / 'urma-bench/ssh-deps'))
    dependencies = Path.cwd() / 'urma-bench/6e11dd554e18b42da60a7a94c57da415d38a03e1/pod-hidden5120-merge/source-git'
    root = Path.cwd() / 'urma-bench' / REVISION / 'pod-hybrid-build'
    connected = {}
    try:
        client = connect_hosts(connected, (4,))[0]
        code = build(connected_client=client, revision=REVISION, tree=TREE, branch=BRANCH,
                     remote='/tmp/mega-moe-ceab9981-hybrid-build-' + REVISION[:8],
                     root=root, build_kind='hybrid', dependency_source=dependencies)
        print(json.dumps({'stage': 'build_only', 'revision': REVISION,
                          'exit_code': code, 'npu_work_started': False}), flush=True)
        return code
    finally:
        for client in connected.values():
            client.close()


if __name__ == '__main__':
    raise SystemExit(main())
