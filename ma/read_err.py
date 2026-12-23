#!/usr/bin/env python3
"""Read rank_0.out and rank_0.err from worker-0 (and rank_8.err from worker-1) to diagnose rc=1."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import run_bench_64p as rb  # noqa: E402
import modelarts_workers as ma  # noqa: E402


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def main() -> int:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    key_file = ma.find_private_key(rb.KEY_PAIR, [Path.home() / ".ssh", Path.home(), Path.cwd()])
    cmd0 = (
        "echo '---R0.OUT---'; cat /tmp/tilexr/admin/logs/out_fm_first_rcq1/rank_0.out 2>/dev/null | tail -n 40; "
        "echo '---R0.ERR---'; cat /tmp/tilexr/admin/logs/out_fm_first_rcq1/rank_0.err 2>/dev/null | tail -n 40; "
        "echo '---R1.ERR---'; cat /tmp/tilexr/admin/logs/out_fm_first_rcq1/rank_1.err 2>/dev/null | tail -n 20"
    )
    rc0, out0, err0 = rb.ssh_run_node(rb.NODES[0], key_file, ssh_bin, cmd0, 30)
    cmd1 = "echo '---R8.ERR---'; cat /tmp/tilexr/admin/logs/out_fm_first_rcq1/rank_8.err 2>/dev/null | tail -n 20"
    rc1, out1, err1 = rb.ssh_run_node(rb.NODES[1], key_file, ssh_bin, cmd1, 30)
    print(clean_text(json.dumps({"w0": out0[-4000:], "w1": out1[-2000:]}, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
