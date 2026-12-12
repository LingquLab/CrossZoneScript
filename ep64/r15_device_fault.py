"""Locate device exceptions from the failed R15 BS64 worker in its own process logs."""
import json
import os
import re
import shlex
import sys
from datetime import datetime
from pathlib import Path

RUN = "routed-prefetch-2fa2c1b-r15"
TAG = "latency-prefetch-mte100"
REV = "2fa2c1b38941cded26d589e70e9c99dbd0374fb7"
STAMP = re.compile(r"\b(\d{4}-\d\d-\d\d)[ T-](\d\d:\d\d:\d\d)(?:[.,](\d{1,6}))?")
PID = re.compile(r"\bPID\s*[:=]\s*(\d+)|\b(?:[A-Z]+)\((\d+),[^)]+\)", re.I)
FIELDS = {
    "device": r"\b(?:dev(?:ice)?(?:[_ ]?id)?|chipId)\s*[:=\[]\s*(\d+)",
    "stream": r"\bstream(?:_?id)?\s*[:=\[]\s*(\d+)",
    "task": r"\btask(?:_?id)?\s*[:=\[]\s*(\d+)",
    "core": r"\bcore\s*[_ ]?id\s*(?:is|[:=\[])\s*(\d+)",
    "kernel": r"\b(?:kernel[_ ]?name|fault kernel_name)\s*(?:is\s*)?[:=\[]\s*[\x27\x22]?([\w.:~-]{1,180})",
}
KINDS = {
    "kernel_error": r"fault kernel|aicore execution abnormally|aicore exception|aivec error",
    "gm_read_oob": r"address for VEC to read GM is out of bounds",
    "trap": r"trap instruction reports an error",
    "source_count_timeout": r"MegaMoE source count timeout",
    "metadata_count_timeout": r"MegaMoE metadata count timeout",
}


def tail(path, limit):
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - limit))
        return stream.read(limit).decode(errors="replace")


def stamp(line):
    match = STAMP.search(line)
    if match:
        day, second, fraction = match.groups()
        return day + " " + second + "." + (fraction or "").ljust(6, "0")


def summarize(line):
    info = {key: m[1] for key, pattern in FIELDS.items() if (m := re.search(pattern, line, re.I))}
    pc = re.search(r"pc start:\s*(0x[\da-f]+),\s*current:\s*(0x[\da-f]+)", line, re.I)
    if pc:
        info["pc_offset"] = hex(int(pc[2], 16) - int(pc[1], 16))
    kinds = [key for key, pattern in KINDS.items() if re.search(pattern, line, re.I)]
    if kinds or ("kernel" in info and re.search(r"\b(error|fault|exception)\b", line, re.I)):
        return dict(info, kinds=kinds)


def inspect(node):
    worker = Path("/tmp/dg-" + RUN) / TAG / "worker.log"
    data = tail(worker, 512 * 1024)
    end = worker.stat().st_mtime
    pids = {a or b for a, b in PID.findall(data)}
    pids.update(re.findall(r"Terminating process (\d+) via signal", data))
    roots = [Path.home() / "ascend/log", Path("/var/log/npu/slog")]
    if path := os.environ.get("ASCEND_PROCESS_LOG_PATH"):
        roots.append(Path(path))
    process_logs = set()
    for root in roots:
        for sub in ("debug/plog", "run/plog", "plog", ""):
            for pid in pids:
                for path in (root / sub).glob(f"plog-{pid}*"):
                    if (re.match(rf"plog-{pid}(?:\D|$)", path.name) and path.is_file()
                            and end - 390 <= path.stat().st_mtime <= end + 120):
                        process_logs.add((path, pid))
    rows = []
    observed = set()

    def add(evidence, pid, source, when=None):
        key = (source, pid, tuple(evidence.get("kinds", [])), evidence.get("device"),
               evidence.get("kernel"), evidence.get("pc_offset"))
        if key not in observed:
            rows.append(dict(evidence, pid=pid, source=source, time=when))
            observed.add(key)

    for path, pid in sorted(process_logs):
        for line in tail(path, 2 * 1024 * 1024).splitlines():
            when = stamp(line)
            if when and end - 390 <= datetime.fromisoformat(when).timestamp() <= end + 5:
                if evidence := summarize(line):
                    add(evidence, pid, "plog", when)
    # Worker stderr is scoped to the launched job. Its unprefixed continuation lines
    # have no reliable PID or timestamp when ranks write concurrently.
    for line in data.splitlines():
        if evidence := summarize(line):
            match = PID.search(line)
            add(evidence, next((v for v in match.groups() if v), None) if match else None, "worker", stamp(line))
    ordered = sorted(rows, key=lambda r: (r["time"] is None, r["time"] or ""))
    return dict(node=node, worker_pid_count=len(pids), matched_plogs=len(process_logs),
                earliest_timestamped=[r for r in ordered if r["time"]][:4],
                named_kernels=[r for r in ordered if r.get("kernel")][:5],
                pc_offsets=[r for r in ordered if "pc_offset" in r][:3],
                observed_kinds=sorted({kind for row in rows for kind in row["kinds"]}))


def main():
    import resume as run
    assert run.cfg["run"] == RUN and run.cfg["candidate"] == REV
    state = json.loads((run.job / "state.json").read_text(encoding="utf-8-sig"))
    assert state["candidate"] == REV and "failed:" + TAG in state["failures"]
    source = Path(__file__).read_text(encoding="utf-8")
    def read(i):
        command = shlex.join([run.cfg["python"], "-c", source, "--node", str(i)])
        rc, raw = run.run_node(i, run.docker(command), 75)
        return {"node": i, "read_rc": rc} if rc else json.loads(raw.strip().splitlines()[-1])
    run.client = run.connect()
    try:
        nodes = run.many(read)
    finally:
        run.client.close()
    print(json.dumps(dict(run=RUN, candidate=REV, case=TAG, nodes=nodes)))
    return int(any("read_rc" in node for node in nodes))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--node"]:
        print(json.dumps(inspect(int(sys.argv[2]))))
    else:
        raise SystemExit(main())
