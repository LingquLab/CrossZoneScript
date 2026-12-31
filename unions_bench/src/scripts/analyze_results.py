#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
#
# 功能：汇总 tilexr_unions_bench 输出的 rank-*.jsonl，校验同机墙钟窗口重叠率 >= 95%，
#       计算全局中位/最慢卡 Goodput、尾延迟 P99/P50 与 Unions 预警/硬边界判定。

import argparse
import glob
import json
import os
import statistics
from typing import Dict, List


def load_records(result_dir: str) -> List[Dict]:
    records = []
    for path in sorted(glob.glob(os.path.join(result_dir, "rank-*.jsonl"))):
        with open(path, encoding="utf-8-sig") as fp:
            for line in fp:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
    return records


def compute_overlap_ratio(group: List[Dict]) -> float:
    windows = [(r["wall_start_ns"], r["wall_stop_ns"]) for r in group if r.get("wall_stop_ns", 0) > r.get("wall_start_ns", 0)]
    if len(windows) < 2:
        return 1.0
    max_start = max(w[0] for w in windows)
    min_stop = min(w[1] for w in windows)
    overlap = max(0, min_stop - max_start)
    shortest = min(w[1] - w[0] for w in windows)
    return (overlap / shortest) if shortest > 0 else 0.0


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze TileXR UnionsBench rank JSONL outputs")
    parser.add_argument("--result-dir", required=True)
    parser.add_argument("--baseline-gbps", type=float, default=0.0, help="Optional baseline GB/s for drop calculation")
    args = parser.parse_args()

    records = load_records(args.result_dir)
    if not records:
        raise SystemExit(f"No rank-*.jsonl found in {args.result_dir}")

    grouped: Dict[str, List[Dict]] = {}
    for r in records:
        key = f"{r['stage']}|{r['backend']}|{r['pattern']}"
        grouped.setdefault(key, []).append(r)

    print("key,ranks,verify_all_ok,overlap_ratio,sum_goodput_GBps,min_rank_GBps,med_rank_GBps,max_p99_p50,drop_pct,status")
    for key, grp in sorted(grouped.items()):
        verify_ok = all(r.get("data_verify_pass", False) for r in grp)
        overlap = compute_overlap_ratio(grp)
        active_bw = [r["e2e_goodput_GBps_median"] for r in grp if r["e2e_goodput_GBps_median"] > 0]
        sum_bw = sum(active_bw)
        min_bw = min(active_bw) if active_bw else 0.0
        med_bw = statistics.median(active_bw) if active_bw else 0.0
        p99_ratios = [
            (r["p99_us"] / r["p50_us"]) for r in grp
            if r.get("p50_us", 0.0) > 0.0 and r.get("p99_us", 0.0) > 0.0
        ]
        max_tail = max(p99_ratios) if p99_ratios else 0.0

        drop_pct = 0.0
        status = "OK"
        if not verify_ok:
            status = "FAIL_VERIFY"
        elif overlap < 0.95:
            status = "WARN_LOW_OVERLAP"
        elif args.baseline_gbps > 0.0 and med_bw > 0.0:
            drop_pct = (1.0 - med_bw / args.baseline_gbps) * 100.0
            if drop_pct > 15.0 or max_tail > 1.5:
                status = "HARD_BOUNDARY"
            elif drop_pct >= 5.0:
                status = "WARN_BOUNDARY"
        elif max_tail > 1.5:
            status = "WARN_TAIL_LATENCY"

        print(
            f"{key},{len(grp)},{verify_ok},{overlap:.4f},"
            f"{sum_bw:.2f},{min_bw:.2f},{med_bw:.2f},{max_tail:.2f},{drop_pct:.2f},{status}"
        )


if __name__ == "__main__":
    main()
