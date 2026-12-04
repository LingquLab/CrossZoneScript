#!/usr/bin/env python3
"""在 rank 1 主机上从已有 plog 和 device-log 提取本次 READ 故障字段。"""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import socket
import sys
import time


KERNEL = "tilexr_urma_coalesce"
STAMP = re.compile(r"(20\d\d-\d\d-\d\d)[ T-](\d\d:\d\d:\d\d)(?:[.,](\d{1,6}))?")
FAULT = re.compile(r"507035|exception|fault|error code|errorStr|vector core|aiv error|aicore error|aic error|aivec error|aicore kernel execute failed", re.I)
KEY = re.compile(r"kernel(?:_?name)?|fault|exception|error|aiv|aicore|(?:current|start|faulting)[ _]*pc|stream[ _]?id|task[ _]?id|mte|vec|ifu|biu|ccu|cube|[ _]pc[=:]|address|addr[=:]|\b[A-Z]{2,}_[A-Z0-9_]*ERR[A-Z0-9_]*", re.I)
SECRET = re.compile(r"password|passwd|secret|token|authorization|credential|api[_ -]?key|cookie|://", re.I)
PID = re.compile(r"(?:\b(?:host[ _]?)?pid\s*[:=]\s*|\b(?:RUNTIME|ASCENDCL|GE|DRIVER)\()(\d+)\b", re.I)


def timestamp(line):
    found = STAMP.search(line)
    if not found:
        return None
    day, clock, fraction = found.groups()
    try:
        stamp = datetime.fromisoformat(day + "T" + clock)
        return stamp.replace(microsecond=int((fraction or "").ljust(6, "0")))
    except ValueError:
        return None


def find_logs(end, deadline):
    roots = [Path.home() / "ascend/log", Path("/var/log/npu"), Path("/var/log/ascend"),
             Path("/tmp/mega-moe-59264a68-0f6015e4/source/run/plog")]
    configured = os.environ.get("ASCEND_PROCESS_LOG_PATH")
    if configured:
        roots.insert(0, Path(configured))
    candidates = {}
    visited = 0
    for root in dict.fromkeys(roots):
        if not root.is_dir():
            continue
        for path, dirs, files in os.walk(root):
            visited += len(dirs) + len(files)
            if time.monotonic() > deadline or visited > 12000:
                break
            depth = len(Path(path).relative_to(root).parts)
            dirs[:] = [d for d in sorted(dirs) if depth < 5 and not re.fullmatch(r"device[-_]?([1-9]\d*)", d)]
            for name in files:
                p = Path(path) / name
                relative = str(p.relative_to(root))
                if not re.search(r"plog|device[-_/]?0|device-app|device-os|slog|runtime", relative, re.I):
                    continue
                try:
                    stat = p.stat()
                    modified = datetime.fromtimestamp(stat.st_mtime)
                    if modified >= end - timedelta(minutes=2) and stat.st_size and not p.is_symlink():
                        candidates[p.resolve()] = (modified, stat.st_size)
                except OSError:
                    continue
    ranked = sorted(candidates, key=lambda p: (abs((candidates[p][0] - end).total_seconds()), str(p)))
    return [str(root) for root in dict.fromkeys(roots) if root.is_dir()], ranked, candidates


def events(path, size, begin, end):
    cap = 2 * 1024 * 1024
    with path.open("rb") as stream:
        if size > cap:
            stream.seek(size - cap)
            stream.readline()
        current = None
        for raw in stream.read(cap).decode("utf-8", "replace").splitlines():
            observed = timestamp(raw)
            if observed is not None:
                current = observed
            if current is not None and begin <= current <= end and (KEY.search(raw) or KERNEL in raw):
                yield current, raw


def main():
    begin, end = map(datetime.fromisoformat, sys.argv[1:3])
    if socket.gethostname().split(".")[0].upper() != "C02-B08-CPU6":
        raise RuntimeError("RANK1_HOST_MISMATCH")
    deadline = time.monotonic() + 16
    roots, files, stats = find_logs(end, deadline)
    matches, anchors, device_sources = {}, [], []
    checked = 0
    for path in files[:72]:
        if time.monotonic() > deadline:
            break
        if path.name.endswith((".gz", ".zip", ".lz4", ".zst")):
            continue
        checked += 1
        if re.search(r"device|slog", str(path), re.I) and len(device_sources) < 12:
            device_sources.append(str(path))
        try:
            rows = list(events(path, stats[path][1], begin, end))
        except OSError:
            continue
        if rows:
            matches[path] = rows
        for stamp, raw in rows:
            if re.search(r"fault kernel_name\s*=\s*" + KERNEL + r"\b", raw, re.I) and not SECRET.search(raw):
                pid = PID.search(raw) or re.search(r"plog[-_](\d+)\b", path.name)
                anchors.append((stamp, path, pid.group(1) if pid else None))

    report = {"host": socket.gethostname(), "device_requested": 0,
              "host_local_window": [begin.isoformat(), end.isoformat()], "log_roots": roots,
              "files_checked": checked, "visible_device_log_sources": device_sources,
              "candidate_file_count": len(files), "search_capped": len(files) > 72 or time.monotonic() > deadline,
              "matching_kernel_fault_anchors": len(anchors), "records": []}
    if not anchors:
        report["files_with_time_matches"] = [str(path) for path in list(matches)[:12]]
        print(json.dumps(report))
        return

    _, anchor_path, pid = min(anchors, key=lambda item: item[0])
    report["host_pid"] = int(pid) if pid else None
    selected = []
    pid_match = re.compile(r"\b" + re.escape(pid) + r"\b") if pid else None
    for path, rows in matches.items():
        same_process_log = path == anchor_path and bool(re.search(r"plog[-_]\d+\b", path.name))
        for stamp, raw in rows:
            if SECRET.search(raw):
                continue
            exact_kernel = KERNEL.lower() in raw.lower()
            exact_pid = (pid_match is not None and
                         any(candidate == pid for candidate in PID.findall(raw)))
            if exact_kernel or exact_pid or same_process_log:
                if re.search(r"launch|507035|errorStr|exception|fault|fail|current[ _]*pc|start[ _]*pc|stream.?id|task.?id|_err", raw, re.I):
                    selected.append((stamp, str(path), raw.strip()))
    for stamp, path, raw in sorted(set(selected))[:24]:
        report["records"].append({"time": stamp.isoformat(), "path": path, "fields": raw[:1250]})
    print(json.dumps(report))


if __name__ == "__main__":
    main()
