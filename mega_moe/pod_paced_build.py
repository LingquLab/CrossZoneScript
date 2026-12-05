#!/usr/bin/env python3
"""在 Pod 4 构建固定 TileXR paced 分支，复用留存的子模块，不启动 NPU。"""
import argparse
import json
import logging
from pathlib import Path
import re
import sys

from pod_deploy_build import main as build
from pod_ep64_mte_read import connect_hosts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    options = json.loads(parser.parse_args().args_file.read_text())
    revision, tree = options["revision"], options["tree"]
    branch = options.get("branch", "codex/urma-paced-batch-bench")
    assert branch in ("codex/urma-paced-batch-bench", "codex/urma-paced-prebuilt-head")
    assert re.fullmatch(r"[0-9a-f]{40}", revision) and re.fullmatch(r"[0-9a-f]{40}", tree)
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench/ssh-deps"))
    dependencies = (Path.cwd() / "urma-bench/6e11dd554e18b42da60a7a94c57da415d38a03e1"
                    / "pod-hidden5120-merge/source-git")
    connected = {}
    logging.disable(logging.CRITICAL)
    try:
        client = connect_hosts(connected, (4,))[0]
        return build(connected_client=client, revision=revision, tree=tree,
                     branch=branch,
                     root=Path.cwd() / "urma-bench" / revision / "pod-paced-build",
                     remote="/tmp/mega-moe-ceab9981-paced-build-" + revision[:8],
                     build_kind="sgl", dependency_source=dependencies)
    finally:
        for client in connected.values():
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
