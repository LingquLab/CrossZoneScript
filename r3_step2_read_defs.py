#!/usr/bin/env python3
"""Read exact v3 writer, v2 reader, and compare_metric definitions for r3 offline replay."""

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


def _clean(text: object, limit: int = 400) -> str:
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
        ref = args.get("git_ref", "ea1e09125a7576872cf2ea15639968c0fd90c5df")
        data = Path(args["green_data_dir"])

        def gshow(rel: str) -> str:
            r = subprocess.run(
                ["git", "-C", str(txr), "show", f"{ref}:{rel}"],
                capture_output=True, text=True, timeout=15, creationflags=NO_WIN,
            )
            return r.stdout if r.returncode == 0 else f"ERR:{r.returncode}:{r.stderr[:120]}"

        cw = gshow("src/diagnostics/preload/compact_writer.h")
        ts = gshow("tools/straggler/tilexr-straggler")
        v2_py = (txr / "tools/straggler/hccl_probe_compact.py").read_text(encoding="utf-8", errors="replace")

        idx_cm = ts.find("def compare_metric")
        cm_snip = ts[max(0, idx_cm - 100):idx_cm + 2800] if idx_cm >= 0 else ""

        idx_hc = ts.find("def analyze_hccl")
        if idx_hc < 0:
            idx_hc = ts.find("def _analyze_hccl")
        if idx_hc < 0:
            idx_hc = ts.find("analyze-hccl")
        hc_snip = ts[max(0, idx_hc - 150):idx_hc + 2800] if idx_hc >= 0 else ""

        defs = [ln for ln in ts.splitlines() if ln.startswith("def ") or "minimum_ns" in ln or "marker_noise_ns" in ln or "persistent_fraction" in ln or "minimum_rounds" in ln or "MAD" in ln or "mad" in ln.lower() and "def " in ln]
        defs_snip = "\n".join(defs[:80])

        # Also read manifest + meta + rank0/clock.json
        w0_man = sorted(data.glob("worker*/manifest.json"))
        man_txt = w0_man[0].read_text(encoding="utf-8", errors="replace")[:1600] if w0_man else ""
        r0_clk = (data / "rank0/clock.json").read_text(encoding="utf-8", errors="replace")[:1200] if (data / "rank0/clock.json").is_file() else ""
        status_txt = (data / "meta/status.json").read_text(encoding="utf-8", errors="replace")[:600] if (data / "meta/status.json").is_file() else ""
        r0_bin = sorted((data / "rank0").glob("hccl_probe.*.bin"))[0]
        r0_hdr = r0_bin.read_bytes()[:80].hex()

        # Find compare_metric and mad/cli defaults lines with line numbers
        cli_lines = []
        for i, ln in enumerate(ts.splitlines(), 1):
            if any(k in ln for k in ("--minimum-ns", "--marker-noise-ns", "--minimum-rounds", "--persistent-fraction", "minimum_ns", "marker_noise_ns", "1.4826", "mad")):
                cli_lines.append(f"{i}:{ln.strip()}")

        r0_clk_full = (data / "rank0/clock.json").read_text(encoding="utf-8", errors="replace") if (data / "rank0/clock.json").is_file() else ""
        sum_txt = (data / "meta/summary.json").read_text(encoding="utf-8", errors="replace") if (data / "meta/summary.json").is_file() else ""
        # Check rank counts & worker dir structure
        ranks = sorted(p.name for p in data.glob("rank*") if p.is_dir())
        workers = sorted(p.name for p in data.glob("worker*") if p.is_dir())
        out = {
            "v2_py_mid": v2_py[1800:5400],
            "r0_clk_tail": r0_clk_full[max(0, len(r0_clk_full) - 1800):],
            "r0_clk_len": len(r0_clk_full),
            "sum_txt": sum_txt[:2000],
            "ranks_n": len(ranks),
            "workers_n": len(workers),
            "w0_files": sorted(p.name for p in (data / "worker0").iterdir()) if (data / "worker0").is_dir() else [],
            "r0_files": sorted(p.name for p in (data / "rank0").iterdir()) if (data / "rank0").is_dir() else [],
        }
        payload = json.dumps(out, ensure_ascii=True)
        sys.stdout.write(payload + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
