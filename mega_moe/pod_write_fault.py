#!/usr/bin/env python3
"""读取 WRITE 失败记录及对应时窗内的设备错误摘要。"""
from datetime import datetime, timedelta
import json
import logging
from pathlib import Path
import re
import shlex
from pod_common import connect

REVISION = "0f6015e4e5d41d819d054d80a073d102b1f49b83"


def main():
    logging.disable(logging.CRITICAL)
    base = Path.cwd()
    root = base / "urma-bench" / REVISION
    label = "parallel-write-13-k4-single"
    summary = json.loads((root / (label + "-summary.json")).read_text(encoding="utf-8"))
    assert "wait for all AIV queues status=507035" in summary["output"] and summary["terminated"]
    outputs = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                        for p in root.glob(label + "-*.log"))
    stamps = re.findall(r"\[(20\d\d-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3,6})\]", outputs)
    receipt = base / "runs" / "urma-parallel-pod-write-0f6015e4" / "1" / "execution" / "stdout.log"
    records = [json.loads(line) for line in receipt.read_text(encoding="utf-8").splitlines() if line.startswith("{")]
    placement = next(row for row in records if "chosen_host_indices" in row)
    assert len(set(placement["chosen_host_indices"])) == 2 and placement["devices"] == [0, 0]
    assert stamps, "launch logs contain no bounded runtime window"
    finish = datetime.fromisoformat(max(stamps))
    begin = max(datetime.fromisoformat(min(stamps)), finish - timedelta(seconds=75)) - timedelta(seconds=5)
    end = finish + timedelta(seconds=8)
    source = Path(__file__).with_name("remote_write_fault.py").read_bytes()
    reports = []
    for rank, index in enumerate(placement["chosen_host_indices"]):
        client = None
        try:
            client = connect(index)
            args = ["timeout", "-k", "3", "30", "python3", "-", begin.isoformat(), end.isoformat()]
            stdin, out, err = client.exec_command(shlex.join(args), timeout=40)
            stdin.write(source)
            stdin.flush()
            stdin.channel.shutdown_write()
            raw, errors = out.read(32000), err.read(8192)
            assert out.channel.recv_exit_status() == 0 and not errors
            row = json.loads(raw)
            row.update(rank=rank, host_index=index, revision=REVISION)
            reports.append(row)
            log = row.get("records", [])
            findings = [r.get("fields", "") for r in log if re.search(
                r"vec.*out of bounds|aivec error|AIX_S_ERROR|pc start|507035|errorStr", r.get("fields", ""), re.I)]
            print(json.dumps({"rank": rank, "host_index": index, "matched": row.get("matching_kernel_fault_anchors"),
                              "exception_excerpt": findings[:7]}))
        except Exception as exc:
            print(json.dumps({"rank": rank, "host_index": index, "collection_error": type(exc).__name__}))
        finally:
            if client is not None:
                client.close()
    (root / "parallel-write-fault-summary.json").write_text(json.dumps(reports, ensure_ascii=False), encoding="utf-8")
    return 0 if reports else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({"error_type": type(exc).__name__, "stage": "correlate_saved_failure"}))
        raise SystemExit(2)
