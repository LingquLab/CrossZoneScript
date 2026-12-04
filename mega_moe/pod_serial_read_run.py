#!/usr/bin/env python3
"""部署已构建的 13 行探针，校验两 rank 的 payload、guard 和 13 条 CQE。"""
import json

from pod_read_one_wqe import HOST_CANDIDATES, main as run
from pod_serial_read_build import REMOTE, REVISION, ROOT


def main():
    placement = json.loads((ROOT / "build-placement.json").read_text(encoding="utf-8"))
    assert placement["revision"] == REVISION and placement["status"] == "PASS"
    assert placement["host_index"] in HOST_CANDIDATES
    return run(root=ROOT, remote=REMOTE, revision=REVISION, rows=13, k=4, cqes=13,
               repeats=5, port=45949, build_host=placement["host_index"])


if __name__ == "__main__":
    raise SystemExit(main())
