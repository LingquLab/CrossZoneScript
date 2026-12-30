#!/usr/bin/env python3
"""Manifest generator and summarizer for 8-node 64-rank CLOS-only URMA + MEM benchmark."""
from __future__ import annotations

import argparse
import collections
import csv
import json
from pathlib import Path


def gen_smoke(out: Path) -> None:
    lines = ["# key\tmode\ttotal_bytes\tchunk_bytes\tmem_pct"]
    # 2688 KiB = 56 * 48 KiB (exact multiple of 56 peers & 1K/3K/4K)
    vol = 56 * 48 * 1024
    for mode in ("pairwise", "alltoall"):
        for pct in (0, 50, 100):
            lines.append(f"{mode}_v2688K_c4K_m{pct:03d}\t{mode}\t{vol}\t4096\t{pct}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {out} ({len(lines) - 1} cases)")


def gen_sweep(out: Path) -> None:
    lines = ["# key\tmode\ttotal_bytes\tchunk_bytes\tmem_pct"]
    # Exact multiples of 56 peers, covering ~0.66 MiB (BS=32 MoE), ~2.6 MiB, ~10.5 MiB, ~31.5 MiB
    # 672 KiB  = 56 * 12 KiB (divisible by 512, 1K, 2K, 3K, 4K)
    # 2688 KiB = 56 * 48 KiB (divisible by 512, 1K, 2K, 3K, 4K, 8K, 16K)
    # 10752 KiB = 56 * 192 KiB (divisible by 512, 1K, 2K, 3K, 4K, 8K, 16K, 64K)
    # 32256 KiB = 56 * 576 KiB (divisible by 512, 1K, 2K, 3K, 4K, 8K, 16K, 64K)
    grid = [
        (56 * 12 * 1024,  [1024, 3072, 4096]),
        (56 * 48 * 1024,  [512, 1024, 2048, 3072, 4096, 16384]),
        (56 * 192 * 1024, [512, 1024, 2048, 3072, 4096, 16384, 65536]),
        (56 * 576 * 1024, [512, 1024, 2048, 3072, 4096, 16384, 65536]),
    ]
    pcts = [0, 10, 20, 30, 40, 50, 70, 100]

    for mode in ("alltoall", "pairwise"):
        for vol, chks in grid:
            vtag = f"{vol // 1024}K"
            for chk in chks:
                ctag = f"{chk // 1024}K" if chk >= 1024 else f"{chk}B"
                for p in pcts:
                    lines.append(f"{mode}_v{vtag}_c{ctag}_m{p:03d}\t{mode}\t{vol}\t{chk}\t{p}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {out} ({len(lines) - 1} cases)")


def summarize(log_path: Path, out_dir: Path) -> None:
    rows = []
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("BENCH_RESULT "):
            rows.append(json.loads(line[len("BENCH_RESULT "):]))
    out_dir.mkdir(parents=True, exist_ok=True)
    if not rows:
        raise RuntimeError(f"No BENCH_RESULT lines in {log_path}")

    fields = list(rows[0].keys())
    with open(out_dir / "results.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    g = collections.defaultdict(list)
    for r in rows:
        g[(r["mode"], int(r["total_bytes"]), int(r["chunk_bytes"]))].append(r)

    md = ["# 8-Node 64-Rank CLOS-Only URMA + MEM Summary\n"]
    md.append("mode     vol    chk  | URMA_a(k)    u_us sub  n/w | MEM_a(k)     m_us | MIX_a(p%)  gain_a | MIX_k(p%)  gain_k | u/m_us")
    for (mode, vol, chk), vs in sorted(g.items()):
        r0 = [x for x in vs if int(x["target_mem_pct"]) == 0][0]
        r100 = [x for x in vs if int(x["target_mem_pct"]) == 100][0]
        mix = [x for x in vs if 0 < int(x["target_mem_pct"]) < 100]
        ba = max(mix, key=lambda x: float(x["acl_bw_gbps"]))
        bk = max(mix, key=lambda x: float(x["kernel_bw_gbps"]))
        ua, uk = float(r0["acl_bw_gbps"]), float(r0["kernel_bw_gbps"])
        ma, mk = float(r100["acl_bw_gbps"]), float(r100["kernel_bw_gbps"])
        bav, bkv = float(ba["acl_bw_gbps"]), float(bk["kernel_bw_gbps"])
        ga = (bav / max(ua, ma) - 1.0) * 100.0
        gk = (bkv / max(uk, mk) - 1.0) * 100.0
        nsw = float(r0["urma_sub_p50_us"]) * 1000.0 / max(1, int(r0["max_wqes_per_qp"]))
        md.append(
            f"{mode:<8} {vol//1024:>5}K {chk:>5} | "
            f"{ua:>5.1f}({uk:>5.1f}) {float(r0['urma_p50_us']):>5.1f} {float(r0['urma_sub_p50_us']):>4.1f} {nsw:>4.1f} | "
            f"{ma:>5.1f}({mk:>5.1f}) {float(r100['mem_p50_us']):>5.1f} | "
            f"{bav:>5.1f}({int(ba['target_mem_pct']):>2}%) {ga:>+5.1f}% | "
            f"{bkv:>5.1f}({int(bk['target_mem_pct']):>2}%) {gk:>+5.1f}% | "
            f"{float(ba['urma_p50_us']):.1f}/{float(ba['mem_p50_us']):.1f}"
        )
    (out_dir / "summary.txt").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"Wrote {out_dir / 'results.csv'} and {out_dir / 'summary.txt'} ({len(rows)} records)")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("gen-smoke")
    p1.add_argument("--out", required=True)
    p2 = sub.add_parser("gen-sweep")
    p2.add_argument("--out", required=True)
    p3 = sub.add_parser("summarize")
    p3.add_argument("--logs", required=True)
    p3.add_argument("--output-dir", required=True)
    args = ap.parse_args()
    if args.cmd == "gen-smoke":
        gen_smoke(Path(args.out))
    elif args.cmd == "gen-sweep":
        gen_sweep(Path(args.out))
    elif args.cmd == "summarize":
        summarize(Path(args.logs), Path(args.output_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
