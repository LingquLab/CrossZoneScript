#!/usr/bin/env python3
"""仅验证模型输出、时间换算和拒绝错误输入的行为。"""
import sys
from pathlib import Path
from report import FIELDS, RECORD, cases, load, report


def rejects(call):
    try:
        call()
    except (ValueError, FileNotFoundError):
        return
    raise AssertionError("accepted invalid data")


def main(root):
    for full, count in ((False, 15), (True, 100)):
        matrix = list(cases(full))
        assert len(set(matrix)) == len(matrix) == count
        table = report(root, 1.0, 2, full)
        data = [line for line in table.splitlines() if line.startswith("| ") and line[2].isdigit()]
        assert len(data) == 2 * count
        assert all(line.count("|") == 11 for line in data[:count])
        assert all(line.count("|") == 15 for line in data[count:])
    rejects(lambda: report(root, 1.0, 1))
    rejects(lambda: report(root, float("nan"), 2))
    rejects(lambda: report(root, 1.0, 3))

    # Force non-serialized timestamps. Neither max local duration nor
    # sum of local durations is the whole-device first-wave latency.
    cfg = (4, 512, 1, 1)
    source = root / "w4-b512-s1-n1-d0-r1.bin"
    sample = [dict(zip(FIELDS, row)) for row in RECORD.iter_unpack(source.read_bytes())]
    for i, row in enumerate(sample):
        start = 1000 + i * 100
        row.update(start=start, firstEnd=start + 80, lastIssue=start + 80,
                   end=start + 500, issueSpans=80, fullSpans=80, markerSpans=160, wait=240)
    probe = root / "parser-model.bin"

    def write():
        probe.write_bytes(b"".join(RECORD.pack(*(r[k] for k in FIELDS)) for r in sample))

    write()
    stats = load(probe, cfg, 0, 2.0)
    assert stats["wave"] == 0.76 and stats["e2e"] == 1.6
    assert stats["per_data"] == stats["per_sqe"] == 20
    assert stats["wait"] == 60 and stats["markerSpans"] == 40
    for key in ("status", "worker", "diag", "measuredSqes", "firstBell", "retired"):
        sample[0][key] += 1
        write()
        rejects(lambda: load(probe, cfg, 0, 2.0))
        sample[0][key] -= 1
    probe.write_bytes(source.read_bytes()[:-1])
    rejects(lambda: load(probe, cfg, 0, 2.0))
    # Reproduce the failed S1 field pattern without altering its original raw.
    first = list(RECORD.unpack((root / "w1-b512-s1-n1-d0-r1.bin").read_bytes()))
    first[:8] = [618332227842277] + [0] * 7
    assert first[FIELDS.index("status")] == 0
    probe.write_bytes(RECORD.pack(*first))
    rejects(lambda: load(probe, (1, 512, 1, 1), 0, 1.0))
    print("issue32 parser passed: 15 standard / 100 full cases, overlap, units, negative cases")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
