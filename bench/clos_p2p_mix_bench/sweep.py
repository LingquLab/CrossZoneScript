#!/usr/bin/env python3
"""Generate coarse/fine sweep manifests and summarize clos_p2p_mix_bench results."""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Tuple


def parse_size(text: str) -> int:
    s = text.strip().upper()
    mult = 1
    if s.endswith("K") or s.endswith("KB") or s.endswith("KIB"):
        mult = 1024
        s = s.rstrip("BIK")
    elif s.endswith("M") or s.endswith("MB") or s.endswith("MIB"):
        mult = 1024 * 1024
        s = s.rstrip("BIM")
    elif s.endswith("G") or s.endswith("GB") or s.endswith("GIB"):
        mult = 1024 * 1024 * 1024
        s = s.rstrip("BIG")
    elif s.endswith("B"):
        s = s[:-1]
    return int(s) * mult


def fmt_size(n: int) -> str:
    if n >= 1024 * 1024 and n % (1024 * 1024) == 0:
        return f"{n // (1024 * 1024)}MiB"
    if n >= 1024 and n % 1024 == 0:
        return f"{n // 1024}KiB"
    return f"{n}B"


def generate_cases(
    out_path: Path,
    volumes: List[int],
    chunks: List[int],
    ratios: List[int],
    active_cards_list: List[int],
    directions: List[str],
    min_chunks: int,
    max_wqes_per_qp: int,
    six_qps: int,
    two_qps: int,
) -> int:
    lines = ["# key\ttotal_bytes\tchunk_bytes\tmem_pct\tactive_cards\tdirection"]
    count = 0
    for direction in directions:
        for active in active_cards_list:
            for total_bytes in volumes:
                for chunk_bytes in chunks:
                    if chunk_bytes < 64 or chunk_bytes % 32 != 0:
                        continue
                    if total_bytes % chunk_bytes != 0:
                        continue
                    n_chunks = total_bytes // chunk_bytes
                    if n_chunks < min_chunks:
                        continue
                    # Worst-case WQEs/QP at 0% MEM (100% URMA) with 3:1 six:two split
                    six_chunks = n_chunks if two_qps == 0 else (n_chunks * 3 + 2) // 4
                    max_qp_wqes = (six_chunks + six_qps - 1) // six_qps if six_qps > 0 else n_chunks
                    if max_qp_wqes >= max_wqes_per_qp:
                        continue
                    for pct in ratios:
                        key = f"a{active}_{direction}_v{fmt_size(total_bytes)}_c{fmt_size(chunk_bytes)}_m{pct:03d}"
                        lines.append(f"{key}\t{total_bytes}\t{chunk_bytes}\t{pct}\t{active}\t{direction}")
                        count += 1
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return count


def load_results(log_paths: List[Path]) -> List[dict]:
    records: Dict[str, dict] = {}
    for p in log_paths:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("BENCH_RESULT "):
                rec = json.loads(line[len("BENCH_RESULT "):])
                records[rec["key"]] = rec
    return list(records.values())


def write_summary(records: List[dict], out_dir: Path, metric: str = "acl_bw_gbps") -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    records.sort(key=lambda r: (
        r["direction"], r["active_cards"], r["total_bytes"], r["chunk_bytes"], r["target_mem_pct"]
    ))

    # Write CSV
    csv_fields = [
        "key", "pass", "world", "active_cards", "direction", "qps_six", "qps_two", "mem_cores",
        "total_bytes", "chunk_bytes", "target_mem_pct", "actual_mem_pct",
        "urma_six_bytes", "urma_two_bytes", "mem_bytes", "slots", "total_wqes", "max_wqes_per_qp",
        "acl_p50_us", "acl_mean_us", "kernel_p50_us",
        "urma_p50_us", "six_p50_us", "two_p50_us", "urma_sub_p50_us",
        "mem_p50_us", "mem_sub_p50_us",
        "acl_bw_gbps", "kernel_bw_gbps", "urma_eff_bw_gbps", "mem_eff_bw_gbps",
    ]
    csv_path = out_dir / "results.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
        w.writeheader()
        for r in records:
            w.writerow(r)

    # Group by (active_cards, direction, total_bytes, chunk_bytes)
    groups: Dict[Tuple[int, str, int, int], List[dict]] = defaultdict(list)
    for r in records:
        groups[(r["active_cards"], r["direction"], r["total_bytes"], r["chunk_bytes"])].append(r)

    md_lines: List[str] = []
    md_lines.append("# P2P CLOS URMA + MEM 混合发送带宽测试汇总\n")
    md_lines.append(f"- 统计口径：`{metric}`（GB/s/rank，10 轮采样取 P50，十进制 `1e9 B/s`），同步列出核内 `kernel_bw_gbps` 与 URMA/MEM 各自耗时。\n")

    # Separate tables per (active_cards, direction)
    modes = sorted({(k[0], k[1]) for k in groups})
    for active, direction in modes:
        md_lines.append(f"\n## 模式：`active_cards={active}` · `{direction}`\n")
        md_lines.append(
            "| 数据量 | 粒度 | 纯URMA (0%) | 纯MEM (100%) | 最佳混合 | 最佳MEM% | 相对max(URMA,MEM)增益 | 混合更优? | 最佳点(URMA_us / MEM_us) | 最佳点并发(URMA_eff + MEM_eff) |"
        )
        md_lines.append("|---:|---:|---:|---:|---:|---:|---:|:---:|---|---|")
        mode_keys = sorted(k for k in groups if k[0] == active and k[1] == direction)
        for key in mode_keys:
            _, _, total_b, chunk_b = key
            rows = sorted(groups[key], key=lambda x: x["target_mem_pct"])
            passed = [r for r in rows if r.get("pass")]
            r0 = next((r for r in passed if r["target_mem_pct"] == 0), None)
            r100 = next((r for r in passed if r["target_mem_pct"] == 100), None)
            mixed = [r for r in passed if 0 < r["target_mem_pct"] < 100]
            bw0 = r0[metric] if r0 else 0.0
            bw100 = r100[metric] if r100 else 0.0
            solo_best = max(bw0, bw100)
            best_mix = max(mixed, key=lambda r: r[metric]) if mixed else None
            if best_mix:
                mix_bw = best_mix[metric]
                gain_pct = ((mix_bw - solo_best) / solo_best * 100.0) if solo_best > 0 else 0.0
                better = "**YES**" if (r0 and r100 and mix_bw > solo_best * 1.01) else ("~" if mix_bw > solo_best else "no")
                times = f"{best_mix['urma_p50_us']:.1f} / {best_mix['mem_p50_us']:.1f}"
                eff = f"{best_mix['urma_eff_bw_gbps']:.1f} + {best_mix['mem_eff_bw_gbps']:.1f} GB/s"
                md_lines.append(
                    f"| {fmt_size(total_b)} | {fmt_size(chunk_b)} | {bw0:.2f} | {bw100:.2f} | "
                    f"**{mix_bw:.2f}** | {best_mix['target_mem_pct']}% ({best_mix['actual_mem_pct']:.1f}%) | "
                    f"{gain_pct:+.2f}% ({mix_bw - solo_best:+.2f}) | {better} | {times} | {eff} |"
                )

        # Detailed ratio curve table
        md_lines.append("\n### 比例扫描明细（ACL P50 GB/s/rank，括号内为核内 Kernel P50 GB/s/rank）\n")
        all_ratios = sorted({r["target_mem_pct"] for k in mode_keys for r in groups[k]})
        header = "| 数据量 | 粒度 | " + " | ".join(f"MEM {p}%" for p in all_ratios) + " |"
        sep = "|---:|---:|" + "|".join("---:" for _ in all_ratios) + "|"
        md_lines.append(header)
        md_lines.append(sep)
        for key in mode_keys:
            _, _, total_b, chunk_b = key
            by_pct = {r["target_mem_pct"]: r for r in groups[key] if r.get("pass")}
            best_bw = max((r[metric] for r in by_pct.values()), default=-1.0)
            cells = []
            for p in all_ratios:
                r = by_pct.get(p)
                if not r:
                    cells.append("-")
                else:
                    s = f"{r[metric]:.2f} ({r['kernel_bw_gbps']:.2f})"
                    if abs(r[metric] - best_bw) < 1e-9:
                        s = f"**{s}**"
                    cells.append(s)
            md_lines.append(f"| {fmt_size(total_b)} | {fmt_size(chunk_b)} | " + " | ".join(cells) + " |")

    md_path = out_dir / "summary.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"Wrote {csv_path} and {md_path} ({len(records)} records)")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("gen")
    g.add_argument("--output", required=True, type=Path)
    g.add_argument("--volumes", default="512K,2M,8M,32M")
    g.add_argument("--chunks", default="1K,4K,8K,16K,64K,256K")
    g.add_argument("--ratios", default="0,20,40,50,60,80,100")
    g.add_argument("--active-cards", default="1,8")
    g.add_argument("--directions", default="uni")
    g.add_argument("--min-chunks", type=int, default=8)
    g.add_argument("--max-wqes-per-qp", type=int, default=4000)
    g.add_argument("--six", type=int, default=16)
    g.add_argument("--two", type=int, default=8)

    s = sub.add_parser("summarize")
    s.add_argument("--logs", nargs="+", required=True, type=Path)
    s.add_argument("--output-dir", required=True, type=Path)
    s.add_argument("--metric", default="acl_bw_gbps", choices=["acl_bw_gbps", "kernel_bw_gbps"])

    args = ap.parse_args()
    if args.cmd == "gen":
        vols = [parse_size(x) for x in args.volumes.split(",") if x.strip()]
        chks = [parse_size(x) for x in args.chunks.split(",") if x.strip()]
        rats = [int(x.strip()) for x in args.ratios.split(",") if x.strip()]
        acts = [int(x.strip()) for x in args.active_cards.split(",") if x.strip()]
        dirs = [x.strip() for x in args.directions.split(",") if x.strip()]
        n = generate_cases(
            args.output, vols, chks, rats, acts, dirs,
            args.min_chunks, args.max_wqes_per_qp, args.six, args.two,
        )
        print(f"Generated {n} cases -> {args.output}")
    elif args.cmd == "summarize":
        recs = load_results(args.logs)
        write_summary(recs, args.output_dir, args.metric)


if __name__ == "__main__":
    main()
