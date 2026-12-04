#!/usr/bin/env python3
"""关联已经保存的 Hydra 日志和 READ rank 1 设备故障。"""
from datetime import datetime, timedelta
import json
import logging
from pathlib import Path
import re
import shlex
from pod_common import connect
from pod_deploy_build import REVISION


def main():
    logging.disable(logging.CRITICAL)
    root = Path.cwd() / "urma-bench" / REVISION
    launcher = root / "read-13-k4-single-summary.json"
    summary = json.loads(launcher.read_text(encoding="utf-8"))
    assert "wait for all AIV queues status=507035" in summary["output"]
    times = re.findall(r"\[(2026-12-04 \d\d:\d\d:[0-5]\d\.\d{3})\]", summary["output"])
    assert times
    first, failure = [datetime.fromisoformat(x) for x in (min(times), max(times))]
    begin = max(first, failure - timedelta(seconds=75)) - timedelta(seconds=5)
    end = failure + timedelta(seconds=8)
    source = Path(__file__).with_name("remote_read_fault.py").read_bytes()
    client = connect(1)
    try:
        argv = ["timeout", "-k", "3", "30", "python3", "-", begin.isoformat(), end.isoformat()]
        stdin, stdout, stderr = client.exec_command(shlex.join(argv), timeout=40)
        stdin.write(source)
        stdin.flush()
        stdin.channel.shutdown_write()
        raw = stdout.read(26000)
        errors = stderr.read(8192)
        code = stdout.channel.recv_exit_status()
        if code != 0 or errors:
            (root / "read-rank1-fault.stderr.log").write_bytes(errors)
            print(json.dumps({"stage": "rank1_log_read", "exit": code, "stderr_bytes": len(errors)}))
            return 2
        report = json.loads(raw)
        report.update(revision=REVISION, rank=1, latest_launch_log_time=failure.isoformat())
        (root / "read-rank1-fault-summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report))
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"stage": "read_rank1_fault", "error_type": type(exc).__name__}))
        raise SystemExit(2)
