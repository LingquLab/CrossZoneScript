#!/usr/bin/env python3
"""从 rank 1 的已确认日志读取故障地址和寄存器。"""
import json
import logging
from pathlib import Path
from pod_common import connect
from pod_deploy_build import REVISION


def main():
    logging.disable(logging.CRITICAL)
    root = Path.cwd() / "urma-bench" / REVISION
    saved = json.loads((root / "read-rank1-fault-summary.json").read_text(encoding="utf-8"))
    assert saved["rank"] == 1 and saved["device_requested"] == 0
    assert any("RUNTIME(2925040,tilexr_urma_coalesce)" in row["fields"] for row in saved["records"])
    source = Path(__file__).with_name("remote_read_fault_detail.py").read_bytes()
    client = connect(1)
    try:
        stdin, out, err = client.exec_command("timeout -k 3 20 python3 -", timeout=30)
        stdin.write(source)
        stdin.flush()
        stdin.channel.shutdown_write()
        raw, errors = out.read(49000), err.read(8192)
        code = out.channel.recv_exit_status()
        if code != 0 or errors:
            (root / "read-rank1-fault-detail.stderr.log").write_bytes(errors)
            print(json.dumps({"stage": "rank1_fault_detail", "exit": code, "stderr_bytes": len(errors)}))
            return 2
        detail = json.loads(raw)
        detail.update(revision=REVISION, rank=1)
        (root / "read-rank1-fault-detail.json").write_text(json.dumps(detail, indent=2), encoding="utf-8")
        print(json.dumps(detail))
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"stage": "rank1_fault_detail", "error_type": type(exc).__name__}))
        raise SystemExit(2)
