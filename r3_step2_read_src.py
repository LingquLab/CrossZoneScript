#!/usr/bin/env python3
"""Generic read-only green inspector for CompactWriter v3 header, analyzer code, and r3 metadata."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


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
        data = Path(args["green_data_dir"])
        part = args.get("part", "cw")

        if part == "cw":
            cw = (txr / "src/diagnostics/preload/compact_writer.h").read_text(encoding="utf-8", errors="replace")
            mf = list(data.rglob("manifest.json"))
            mf_txt = mf[0].read_text(encoding="utf-8", errors="replace")[:1600] if mf else ""
            meta = {}
            mdir = data / "meta"
            if mdir.is_dir():
                for p in sorted(mdir.iterdir()):
                    if p.is_file():
                        meta[p.name] = p.read_text(encoding="utf-8", errors="replace")[:800]
            # Peek rank0 bin header + record count + file size
            r0_bins = sorted((data / "rank0").glob("hccl_probe.*.bin"))
            r0_info = {}
            if r0_bins:
                sys.path.insert(0, str(txr / "tools/straggler"))
                import hccl_probe_compact as hpc
                rk, sz, recs, st = hpc.read_compact(r0_bins[0])
                r0_info = {
                    "name": r0_bins[0].name, "size": r0_bins[0].stat().st_size,
                    "rank": rk, "world_size": sz, "n_recs": len(recs), "stats": st,
                    "rec0": recs[0] if recs else None,
                    "rec1": recs[1] if len(recs) > 1 else None,
                    "rec_last": recs[-1] if recs else None,
                    "comms_count": len({r.get("comm") for r in recs}),
                    "ops_types": sorted({str(r.get("op")) for r in recs})[:20],
                    "raw_hdr_hex": r0_bins[0].read_bytes()[:64].hex(),
                }
            out = {"cw_len": len(cw), "cw_head": cw[:9000], "manifest": mf_txt, "meta": meta, "r0": r0_info}
        else:
            ts_dir = txr / "tools/straggler"
            ts_files = sorted(p.name for p in ts_dir.iterdir() if p.is_file())
            # Also read compare_samples / analyze logic from tilexr-straggler or helper module
            an_txt = ""
            for fn in ts_files:
                fp = ts_dir / fn
                txt = fp.read_text(encoding="utf-8", errors="replace")
                if "def compare_samples" in txt:
                    idx = txt.index("def compare_samples")
                    an_txt += f"\n=== {fn} ===\n" + txt[max(0, idx - 300):idx + 6500]
            cw = (txr / "src/diagnostics/preload/compact_writer.h").read_text(encoding="utf-8", errors="replace")
            out = {"ts_files": ts_files, "cw_tail": cw[8800:], "analysis_snip": an_txt[:8500]}

        sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
