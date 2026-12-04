#!/usr/bin/env python3
"""在 Pod 上构建 13 行串行 READ 对照。"""
import json
import logging
from pathlib import Path
import sys

from pod_common import connect
from pod_deploy_build import main as build

REVISION = "fcbc084b8cd264cbfbfb79606530f3cca0ad1f42"
TREE = "6f4882c6922fa037b198d6c166bf3cecd640371f"
BRANCH = "codex/mega-moe-urma-serial-read"
REMOTE = "/tmp/mega-moe-ceab9981-serial-" + REVISION[:8]
ROOT = Path.cwd() / "urma-bench" / REVISION / "pod4-7"


def main():
    logging.disable(logging.CRITICAL)
    ROOT.mkdir(parents=True, exist_ok=True)
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench" / "ssh-deps"))
    for index in (4, 7, 5):
        try:
            client = connect(index)
        except Exception as exc:
            print(json.dumps({"host_index": index, "stage": "connect", "error_type": type(exc).__name__}))
            continue
        with client:
            if build(client, revision=REVISION, tree=TREE, branch=BRANCH, remote=REMOTE, root=ROOT):
                return 2
        report = {"host_index": index, "revision": REVISION, "status": "PASS"}
        (ROOT / "build-placement.json").write_text(json.dumps(report), encoding="utf-8")
        print(json.dumps(report))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
