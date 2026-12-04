#!/usr/bin/env python3
"""在已确认的 PID 和设备日志中读取首个 AIV 故障的短摘要。"""
import json
from pathlib import Path
import re

PLOG = Path("/root/ascend/log/debug/plog/plog-2925040_20261204185312540.log")
DEVICE_LOG = Path("/root/ascend/log/run/device-0/device-2925040_20261204185307795.log")
TIMESTAMP = re.compile(r"2026-12-04[ T-]18:53:(\d{2})")
REGISTERS = re.compile(r"\b((?:sc|su|mte|vec|ifu|biu|ccu|cube|aic|aiv)\s+error\s+info)\s*:\s*"
                       r"(0x[0-9a-f]+(?:\s*,\s*0x[0-9a-f]+)*)", re.I)
DETAIL = re.compile(r"PrintDavidCoreInfo|AIX_S_ERROR|\berrorstr\b|exception|(?:\b(?:start|current|faulting)\s*pc|\bpc\s*(?:start|current))|"
                    r"\bfault\b|\b(?:mte|vec|ifu|biu|ccu|aiv)[_ -](?:error|err)|illegal|out of range|misalign|"
                    r"\b(?:addr|address|physical_addr|virtual_addr|far)\s*[:=]\s*0x", re.I)
SENSITIVE = re.compile(r"password|passwd|secret|(?:access|auth)[_ -]?token|authorization|credential|api[_ -]?key|cookie|://", re.I)


def inspect(path):
    if not path.is_file():
        return {"path": str(path), "exists": False}
    result = {"path": str(path), "exists": True, "bytes": path.stat().st_size, "records": []}
    current = None
    truncated = False
    with path.open("rb") as stream:
        sample = stream.read(2 * 1024 * 1024 + 1)
        truncated = len(sample) > 2 * 1024 * 1024
    result["byte_cap_reached"] = truncated
    result["timestamp_matches"] = 0
    result["detail_matches"] = 0
    for line in sample[:2 * 1024 * 1024].decode("utf-8", "replace").splitlines():
        time_match = TIMESTAMP.search(line)
        if time_match:
            current = int(time_match[1])
            if 7 <= current <= 15:
                result["timestamp_matches"] += 1
        in_window = current is not None and 7 <= current <= 15
        by_device_file = path == DEVICE_LOG and current is None and bool(DETAIL.search(line))
        if not (in_window or by_device_file) or not DETAIL.search(line) or SENSITIVE.search(line):
            continue
        if path == PLOG and "2925040" not in line:
            continue
        if path == PLOG and not re.search(r"PrintDavidCoreInfo|AIX_S_ERROR|0x715005e|fault kernel_name|addr(?:ess)?\s*[:=]", line, re.I):
            continue
        result["detail_matches"] += 1
        if len(result["records"]) < 12:
            record = {"time_bound": "wall_clock" if in_window else "PID-bound device file without wall-clock match",
                      "line": line.strip()[:1600]}
            registers = dict(REGISTERS.findall(line))
            if registers:
                record["registers"] = registers
            result["records"].append(record)
    return result


print(json.dumps({"pid": 2925040, "device": 0, "logs": [inspect(PLOG), inspect(DEVICE_LOG)]}))
