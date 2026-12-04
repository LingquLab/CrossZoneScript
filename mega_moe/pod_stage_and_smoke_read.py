#!/usr/bin/env python3
"""在索引 0、1 上复用两条 SSH 连接，部署成功后顺序执行 READ 首测。"""
import json
import logging
from pathlib import Path
from pod_common import connect
from pod_deploy_build import REVISION
from pod_read import main as smoke_read
from pod_stage_read_runtime import main as stage_read


def main():
    logging.disable(logging.CRITICAL)
    clients = []
    root = Path.cwd() / "urma-bench" / REVISION
    try:
        for index in (0, 1):
            try:
                clients.append(connect(index))
            except Exception as exc:
                failure = {"revision": REVISION, "stage": "initial_password_auth",
                           "host_index": index, "error_type": type(exc).__name__}
                (root / "stage-and-smoke-auth-failure.json").write_text(json.dumps(failure), encoding="utf-8")
                print(json.dumps(failure))
                return 2
        stage_status = stage_read(clients)
        return stage_status if stage_status else smoke_read(clients=clients)
    finally:
        for client in clients:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
