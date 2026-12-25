#!/usr/bin/env python3
"""Diagnostic/progress launcher for r3_analyze_part1.py with per-rank logging and mode support."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
import warnings

warnings.simplefilter("ignore")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def main() -> int:
    t0 = time.perf_counter()
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        work_dir = Path(args["work_dir"])
        work_dir.mkdir(parents=True, exist_ok=True)
        (work_dir / "launcher_ping.txt").write_text(f"started={time.time()}\n", encoding="utf-8")
        mode = args.get("mode", "probe")
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import r3_analyze_part1 as p1

        data_dir = Path(args["green_data_dir"])
        txr_root = Path(args["green_tilexr_root"])
        if mode == "full":
            sys.argv = [str(Path(p1.__file__)), "--args-file", ns.args_file]
            return p1.main()
        if mode == "probe":
            # Verify rank0 0B self-check and time 1 rank parse + encode
            r0_path = sorted((data_dir / "rank0").glob("hccl_probe.*.bin"))[0]
            t1 = time.perf_counter()
            r0 = p1.parse_v2_raw(r0_path)
            t_parse = time.perf_counter() - t1
            t2 = time.perf_counter()
            _, s8 = p1.encode_v3_exact(r0, shift=8)
            t_s8 = time.perf_counter() - t2
            t3 = time.perf_counter()
            _, s0 = p1.encode_v3_exact(r0, shift=0)
            t_s0 = time.perf_counter() - t3
            # Verify against official hccl_probe_compact.py
            sys.path.insert(0, str(txr_root / "tools/straggler"))
            import hccl_probe_compact as hpc_mod
            off_r, off_s, off_recs, off_stat = hpc_mod.read_compact(r0_path)
            v2_match = (
                (off_r, off_s) == (r0["header"][0], r0["header"][1])
                and len(off_recs) == len(r0["rec_sig"])
                and off_stat["dropped"] == r0["dropped"]
                and sum(x["begin_cycle"] for x in off_recs) == sum(r0["rec_beg"])
                and sum(x["end_cycle"] for x in off_recs) == sum(r0["rec_end"])
                and sum(x["sequence"] for x in off_recs) == sum(r0["rec_seq"])
                and sum(x["age_ns"] for x in off_recs) == sum(r0["rec_age"])
            )
            del off_recs
            # Time fast_v3_count_segments x 27 configs on rank0
            sig_id_map, sig_raw_lens, lane_id_map = {}, [], {}
            rec_fsig, rec_flane, rec_step = [], [], []
            lane_k = {}
            keep_lists = {(kf, oe): [] for kf, oe in p1.CONFIGS}
            freq = r0["header"][4]
            thresh = 10 * freq
            step, max_b = 0, 0
            for i, ident in enumerate(r0["rec_sig"]):
                beg = r0["rec_beg"][i]
                if i > 0 and beg > max_b and (beg - max_b) > thresh:
                    step += 1
                    lane_k = {}
                if beg > max_b:
                    max_b = beg
                rec_step.append(step)
                sr = r0["sigs"][ident]
                sid = sig_id_map.get(sr)
                if sid is None:
                    sid = len(sig_id_map)
                    sig_id_map[sr] = sid
                    sig_raw_lens.append(len(sr))
                rec_fsig.append(sid)
                ln = r0["sig_meta"][ident][4]
                lid = lane_id_map.get(ln)
                if lid is None:
                    lid = len(lane_id_map)
                    lane_id_map[ln] = lid
                rec_flane.append(lid)
                k = lane_k.get(lid, 0)
                lane_k[lid] = k + 1
                for kf, oe in p1.CONFIGS:
                    if k < kf or (k - kf) % oe == 0:
                        keep_lists[(kf, oe)].append(i)
            cinfo = [(c[0], c[1], c[2], c[3]) for c in r0["clocks"]]
            all_idx = list(range(len(rec_fsig)))
            t4 = time.perf_counter()
            f8, f8_sig, _ = p1.fast_v3_count_segments(
                rec_fsig, rec_flane, sig_raw_lens, r0["rec_clk"], cinfo,
                r0["rec_seq"], r0["rec_beg"], r0["rec_end"], r0["rec_age"], r0["rec_flg"],
                rec_step, all_idx, 10, 8,
            )
            f0, _, _ = p1.fast_v3_count_segments(
                rec_fsig, rec_flane, sig_raw_lens, r0["rec_clk"], cinfo,
                r0["rec_seq"], r0["rec_beg"], r0["rec_end"], r0["rec_age"], r0["rec_flg"],
                rec_step, all_idx, 10, 0,
            )
            for kf, oe in p1.CONFIGS:
                for S in (1, 5, 10):
                    p1.fast_v3_count_segments(
                        rec_fsig, rec_flane, sig_raw_lens, r0["rec_clk"], cinfo,
                        r0["rec_seq"], r0["rec_beg"], r0["rec_end"], r0["rec_age"], r0["rec_flg"],
                        rec_step, keep_lists[(kf, oe)], S, 8,
                    )
            t_fast26 = time.perf_counter() - t4
            rss, peak = p1._rss_mb()
            # Also check if any python process has high CPU / memory (no args printed)
            ps = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-Process python* -ErrorAction SilentlyContinue | Select-Object Id,CPU,WorkingSet64 | ConvertTo-Json -Compress"],
                capture_output=True, text=True, timeout=10, creationflags=NO_WIN,
            )
            out = {
                "mode": "probe",
                "v2_match": v2_match,
                "rank0_ops": len(r0["rec_sig"]),
                "rank0_steps": step + 1,
                "shift8": s8["total"], "shift8_exp": 427027,
                "shift8_counts": s8["counts"], "shift8_bytes": s8["bytes"],
                "shift0": s0["total"], "shift0_exp": 584694,
                "fast_s8": f8, "fast_s8_sig": f8_sig, "fast_s0": f0,
                "timing_s": {
                    "parse": round(t_parse, 3), "s8": round(t_s8, 3),
                    "s0": round(t_s0, 3), "fast_sweep": round(t_fast26, 3),
                    "est_256_s": round((t_parse + t_fast26) * 256, 1),
                    "total_s": round(time.perf_counter() - t0, 3),
                },
                "rss_mb": round(rss, 1), "peak_rss_mb": round(peak, 1),
                "py_procs": ps.stdout.strip()[:600],
            }
            sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
            return 0
        sys.stdout.write(json.dumps({"err": f"unknown mode {mode}"}) + "\n")
        return 0
    except Exception as exc:
        import traceback
        sys.stdout.write(json.dumps({
            "error": type(exc).__name__, "detail": str(exc)[:400],
            "tb": traceback.format_exc()[-1000:],
        }, ensure_ascii=True) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
