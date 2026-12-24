#!/usr/bin/env python3
"""Read full rank_1.err from v0_base_f08ee25_all, then binary-search e3b3d85 vs 7fa28f6 on job 5acee339."""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import modelarts_workers as ma  # noqa: E402
import run_ablation_5acee as ra  # noqa: E402

COMMITS = [
    ("e3b3d85", "e3b3d8599aaf632833a424d145b97b3c61230813", 29970, 41),
    ("7fa28f6", "7fa28f6", 29980, 42),
]


def main() -> int:
    ssh_bin = ma.find_openssh_tool("ssh") or "ssh"
    key_file = ma.find_private_key(ra.KEY_PAIR, [Path.home() / ".ssh", Path.home(), Path.cwd()])

    # 1. Read full rank_1.err from previous v0_base_f08ee25_all (first 2000 chars!)
    rc0, r1_err_head, _ = ra.ssh_run(
        ra.NODES[0], key_file, ssh_bin,
        "head -c 2000 /tmp/tilexr/admin/logs/v0_base_f08ee25_all/rank_1.err 2>/dev/null || true", 20,
    )

    # 2. Clone repo with depth=25 to get e3b3d85 and 7fa28f6
    tmp_dir = Path(tempfile.mkdtemp(prefix="dg_bisect_"))
    blobs = {}
    try:
        repo_dir = tmp_dir / "repo"
        subprocess.run(
            ["git", "clone", "--quiet", "--depth", "25", "--branch", ra.BRANCH, ra.REPO_URL, str(repo_dir)],
            check=True, capture_output=True, text=True, timeout=90,
        )
        for tag, ref, _, _ in COMMITS:
            subprocess.run(["git", "-C", str(repo_dir), "checkout", "--quiet", ref], check=True, timeout=30)
            blobs[tag] = {rel: (repo_dir / rel).read_bytes() for rel in ra.REMOTE_FILES}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    out_runs = []
    try:
        for tag, _, port, dom in COMMITS:
            rec = {"tag": tag}
            ok_u, msg_u = ra.upload_files(key_file, ssh_bin, blobs[tag])
            if not ok_u:
                rec["err"] = msg_u
                out_runs.append(rec)
                continue
            ok_b, msg_b = ra.build_variant(key_file, ssh_bin, "")
            rec["build_ok"] = ok_b
            if not ok_b:
                rec["build_err"] = msg_b
                out_runs.append(rec)
                continue
            ra.cleanup_stragglers(key_file, ssh_bin)
            ok_r, lines = ra.launch_phase(key_file, ssh_bin, f"bisect_{tag}", "all", port, dom)
            rec["bench_ok"] = ok_r
            rec["lines"] = lines[:8]
            if not ok_r:
                _, ehead, _ = ra.ssh_run(
                    ra.NODES[0], key_file, ssh_bin,
                    f"for f in /tmp/tilexr/admin/logs/bisect_{tag}_all/rank_*.err; do [ -s \"$f\" ] && echo \"===$f===\" && head -c 1200 \"$f\" && break; done",
                    20,
                )
                rec["err_head"] = ehead[-1200:]
            out_runs.append(rec)
    finally:
        ra.cleanup_stragglers(key_file, ssh_bin)

    print(ra.clean_text(json.dumps({
        "ok": True,
        "v0_r1_err_head": r1_err_head,
        "runs": out_runs,
    }, ensure_ascii=False, indent=2)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
