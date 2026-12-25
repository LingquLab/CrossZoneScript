#!/usr/bin/env python3
"""Generic read-only green inspector for CompactWriter v3 source and analyzer logic via git show."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _clean(text: object, limit: int = 500) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        txr = Path(args["green_tilexr_root"])
        ref = args.get("git_ref", "HEAD")
        part = args.get("part", "cw_v3")

        def gshow(rel):
            r = subprocess.run(["git", "-C", str(txr), "show", f"{ref}:{rel}"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN)
            return r.stdout if r.returncode == 0 else f"ERR:{r.returncode}:{r.stderr[:120]}"

        if part == "cw_v3":
            wt = subprocess.run(["git", "-C", str(txr), "worktree", "list"], capture_output=True, text=True, timeout=10, creationflags=NO_WIN).stdout
            cw = gshow("src/diagnostics/preload/compact_writer.h")
            # Also check tools/straggler/ listing in ref
            ls = subprocess.run(["git", "-C", str(txr), "ls-tree", "--name-only", ref, "tools/straggler/"], capture_output=True, text=True, timeout=10, creationflags=NO_WIN).stdout.splitlines()
            out = {"worktrees": wt[:600], "cw_len": len(cw), "cw": cw[:9500], "ts_ls": ls}
        elif part == "analysis":
            an = gshow("tools/straggler/hccl_probe_analysis.py")
            if an.startswith("ERR:"):
                an = gshow("tools/straggler/tilexr-straggler")
            # Find compare_samples and analyze entry
            idx = an.find("def compare_samples")
            snip = an[max(0, idx - 200):idx + 7000] if idx >= 0 else an[:7000]
            # Also read hccl_probe_compact.py _V3 + _lane + encoder constants
            hpc = gshow("tools/straggler/hccl_probe_compact.py")
            # Also check r3 rank0 time-gap clusters & manifest/config
            data = Path(args["green_data_dir"])
            sys.path.insert(0, str(txr / "tools/straggler"))
            import hccl_probe_compact as hpc_mod
            r0_b = sorted((data / "rank0").glob("hccl_probe.*.bin"))[0]
            _, _, recs, _ = hpc_mod.read_compact(r0_b)
            gaps = []
            for i in range(1, len(recs)):
                dt = (recs[i]["begin_cycle"] - recs[i - 1]["begin_cycle"]) / 1e9
                if dt > 2.0:
                    gaps.append([i, round(dt, 2), round((recs[i]["begin_cycle"] - recs[0]["begin_cycle"]) / 1e9, 2)])
            cfg_txt = (data / "meta/config.json").read_text(encoding="utf-8", errors="replace") if (data / "meta/config.json").is_file() else ""
            out = {
                "an_len": len(an), "an_has_cmp": idx >= 0, "an_snip": snip,
                "hpc_head": hpc[:2800],
                "r0_gaps_gt2s": gaps[:20],
                "r0_gaps_count": len(gaps),
                "cfg_tail": cfg_txt[600:1800],
            }
        elif part == "cw_v3_part2":
            cw = gshow("src/diagnostics/preload/compact_writer.h")
            an = gshow("tools/straggler/hccl_probe_analysis.py")
            out = {"cw_part2": cw[9300:], "an_rest_keys": [ln for ln in an.splitlines() if ln.startswith("def ")][:40]}
        else:
            out = {"err": f"unknown part {part}"}

        sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
