#!/usr/bin/env python3
"""在 Pod 上运行只改 SIMT launch UB 的 13 行 READ 对照。"""
import json
import logging
from pathlib import Path
import sys

from pod_common import connect
from pod_deploy_build import main as build
from pod_read_one_wqe import HOST_CANDIDATES, main as run

REVISION = "67cab53c20a7e7430ed7249f84b2b65f03b338c7"
TREE = "b03c33c41537a34c893dca191ffa560736f53e4d"
BRANCH = "codex/mega-moe-read-simt-ub"
REMOTE = "/tmp/mega-moe-ceab9981-simt-ub-" + REVISION[:8]
ROOT = Path.cwd() / "urma-bench" / REVISION / "pod47-simt-ub"


def main(*, compare=False):
    logging.disable(logging.CRITICAL)
    ROOT.mkdir(parents=True, exist_ok=True)
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench" / "ssh-deps"))
    for index in HOST_CANDIDATES:
        try:
            client = connect(index)
        except Exception as exc:
            print(json.dumps({"host_index": index, "stage": "connect", "error_type": type(exc).__name__}))
            continue
        with client:
            if build(client, revision=REVISION, tree=TREE, branch=BRANCH, remote=REMOTE, root=ROOT):
                return 2
        print(json.dumps({"build_host": index, "revision": REVISION, "local_memory_bytes": 131072}))
        if compare:
            return run(root=ROOT, remote=REMOTE, revision=REVISION, rows=256, k=4, cqes=1,
                       repeats=20, port=45950, build_host=index, submits=("batch", "coalesce"), warmups=5)
        return run(root=ROOT, remote=REMOTE, revision=REVISION, rows=13, k=4, cqes=1,
                   repeats=5, port=45950, build_host=index)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
