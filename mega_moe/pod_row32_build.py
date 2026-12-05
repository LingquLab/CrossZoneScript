#!/usr/bin/env python3
"""只构建固定版本的行 owner 带宽测试，不启动 NPU 测试。"""
import argparse
import json
from pathlib import Path
import sys

from pod_deploy_build import main as build


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True, type=Path)
    args = parser.parse_args()
    options = json.loads(args.args_file.read_text(encoding="utf-8"))
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench" / "ssh-deps"))
    baseline = (Path.cwd() / "urma-bench" / "6e11dd554e18b42da60a7a94c57da415d38a03e1"
                / "pod-hidden5120-merge" / "source-git")
    revision = options["revision"]
    return build(revision=revision, tree=options["tree"], branch="codex/urma-row32-mem-fullmesh",
                 root=Path.cwd() / "urma-bench" / revision / "pod-row32-build",
                 remote="/tmp/mega-moe-ceab9981-row32-build-" + revision[:8],
                 build_kind="sgl", dependency_source=baseline)


if __name__ == "__main__":
    raise SystemExit(main())
