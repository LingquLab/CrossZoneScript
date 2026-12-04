#!/usr/bin/env python3
"""采集 rank 1 的设备故障详情，并在原 Pod 构建目录定位 PC。"""
import json
import logging
from pathlib import Path
import shlex
from pod_common import connect
from pod_deploy_build import REVISION
from pod_read_fault_detail import main as read_fault_detail


def map_pc(root, args=()):
    client = connect(0)
    try:
        source = Path(__file__).with_name("remote_read_pc.py").read_bytes()
        command = shlex.join(["timeout", "-k", "5", "205", "python3", "-", *args])
        stdin, out, err = client.exec_command(command, timeout=225)
        stdin.write(source)
        stdin.flush()
        stdin.channel.shutdown_write()
        raw, errors = out.read(24576), err.read(8192)
        code = out.channel.recv_exit_status()
        if code or errors:
            (root / "read-pc.stderr.log").write_bytes(errors)
            print(json.dumps({"stage": "pc_mapping", "exit": code, "stderr_bytes": len(errors)}))
            return 2
        report = json.loads(raw)
        report.update(revision=REVISION, build_host_index=0)
        (root / "read-pc.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report))
        return 0
    finally:
        client.close()


def main():
    logging.disable(logging.CRITICAL)
    root = Path.cwd() / "urma-bench" / REVISION
    status = 0
    detail = root / "read-rank1-fault-detail.json"
    actions = [("pc_mapping", lambda: map_pc(root))]
    if not detail.is_file():
        actions.insert(0, ("rank1_fault_detail", read_fault_detail))
    for stage, action in actions:
        try:
            status |= action()
        except Exception as exc:
            record = {"stage": stage, "error_type": type(exc).__name__}
            (root / (stage + "-failure.json")).write_text(json.dumps(record), encoding="utf-8")
            print(json.dumps(record))
            status = 2
    return status


if __name__ == "__main__":
    raise SystemExit(main())
