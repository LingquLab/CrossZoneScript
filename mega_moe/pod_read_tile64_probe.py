#!/usr/bin/env python3
"""构建并运行 64 行组 Tile 的 READ/single 对照。"""
import json
import logging
from pathlib import Path
from pod_common import connect
from pod_deploy_build import REVISION, main as build
from pod_read import main as run_read
from pod_stage_read_runtime import main as stage


def main():
    logging.disable(logging.CRITICAL)
    root = Path.cwd() / "urma-bench" / REVISION
    root.mkdir(parents=True, exist_ok=True)
    clients = []
    try:
        for index in (0, 1):
            try:
                clients.append(connect(index))
            except Exception as exc:
                result = {"stage": "ssh_auth", "host_index": index, "error_type": type(exc).__name__}
                (root / "tile64-connect-failure.json").write_text(json.dumps(result), encoding="utf-8")
                print(json.dumps(result))
                return 2
        for action in (lambda: build(clients[0]), lambda: stage(clients),
                       lambda: run_read(clients=clients, single_only=True)):
            status = action()
            if status:
                return status
        return 0
    finally:
        for client in clients:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
