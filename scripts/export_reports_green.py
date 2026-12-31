#!/usr/bin/env python3
"""Export benchmark reports and raw 585-case CSVs to green-local Desktop folder."""

from __future__ import annotations

import csv
import json
import shutil
import subprocess
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ENTRY = "root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
SSH_PORT = "32364"
JOB = "ma-job-359c3b01-2e43-43d9-ad9a-e6bc022c6bb6"
W0 = f"{JOB}-worker-0.{JOB}"
RUN_ROOT = "/mnt/sfsturbo/tilexr/workspaces/d00943142/runs/20261231_clos_scale_final"


def fetch_585_csv(out_dir: Path) -> list[str]:
    key = str(Path.home() / ".ssh" / "public_huabei3_fp8.pem")
    proxy = (
        f'ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-i "{key}" -p {SSH_PORT} -W %h:%p {ENTRY}'
    )
    remote_py = f'''import json, pathlib
root = pathlib.Path('{RUN_ROOT}')
subs = ['mix_24u_32m', 'urma_36qp', 'urma_48qp', 'mem_48c', 'mem_56c']
print('===JSONL===')
for sub in subs:
    p = root / sub / 'node0' / 'rank0.log'
    if not p.is_file():
        continue
    for ln in p.read_text(encoding='utf-8', errors='replace').splitlines():
        if ln.startswith('BENCH_RESULT '):
            d = json.loads(ln[13:])
            d['run_group'] = sub
            print(json.dumps(d, ensure_ascii=False))
'''
    p = subprocess.run(
        [
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", f"ProxyCommand={proxy}", "-i", key, "-p", "2222",
            f"root@{W0}", "python3 -",
        ],
        input=remote_py.encode("utf-8"),
        capture_output=True,
        timeout=45,
    )
    if p.returncode != 0:
        return []
    out = p.stdout.decode("utf-8", "replace")
    k = out.find("===JSONL===")
    if k < 0:
        return []
    rows = [json.loads(ln) for ln in out[k + 11:].splitlines() if ln.strip().startswith("{")]
    if not rows:
        return []

    written = []
    # 1) Full raw 585-case CSV
    raw_csv = out_dir / "all_585_results.csv"
    fields = ["run_group"] + [f for f in rows[0].keys() if f != "run_group"]
    with raw_csv.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    written.append(str(raw_csv))

    # 2) Master comparison CSV (39 rows: U24/U36/U48, M32/M48/M56, 0%..100%, g_def, g_max)
    by_grp: dict[str, dict[tuple[int, int], dict]] = {}
    curves: dict[tuple[int, int], dict[int, dict]] = {}
    for r in rows:
        key_vc = (int(r["total_bytes"]), int(r["chunk_bytes"]))
        grp = r["run_group"]
        if grp == "mix_24u_32m":
            curves.setdefault(key_vc, {})[int(r["target_mem_pct"])] = r
        else:
            by_grp.setdefault(grp, {})[key_vc] = r

    piv_csv = out_dir / "summary_64p_master.csv"
    pct_cols = [f"mix_{p}pct_acl" for p in range(0, 101, 10)]
    piv_fields = [
        "total_kib", "per_peer_kib", "chunk_bytes",
        "urma_24qp_acl", "urma_36qp_acl", "urma_48qp_acl",
        "mem_32c_acl", "mem_48c_acl", "mem_56c_acl",
        "best_mix_acl", "best_mix_pct", "gain_vs_default_pct", "gain_vs_max_solo_pct",
        "best_mix_kern", "best_mix_kern_pct", "gain_kern_vs_max_solo_pct",
        "best_urma_us", "best_mem_us",
    ] + pct_cols
    with piv_csv.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=piv_fields)
        w.writeheader()
        for vc in sorted(curves.keys()):
            d = curves[vc]
            r0, r100 = d[0], d[100]
            mix = [d[p] for p in range(10, 100, 10)]
            ba = max(mix, key=lambda x: float(x["acl_bw_gbps"]))
            bk = max(mix, key=lambda x: float(x["kernel_bw_gbps"]))
            u24 = float(r0["acl_bw_gbps"])
            u36 = float(by_grp["urma_36qp"][vc]["acl_bw_gbps"])
            u48 = float(by_grp["urma_48qp"][vc]["acl_bw_gbps"])
            m32 = float(r100["acl_bw_gbps"])
            m48 = float(by_grp["mem_48c"][vc]["acl_bw_gbps"])
            m56 = float(by_grp["mem_56c"][vc]["acl_bw_gbps"])
            a_def = max(u24, m32)
            a_max = max(u24, u36, u48, m32, m48, m56)
            k_max = max(
                float(r0["kernel_bw_gbps"]),
                float(by_grp["urma_36qp"][vc]["kernel_bw_gbps"]),
                float(by_grp["urma_48qp"][vc]["kernel_bw_gbps"]),
                float(r100["kernel_bw_gbps"]),
                float(by_grp["mem_48c"][vc]["kernel_bw_gbps"]),
                float(by_grp["mem_56c"][vc]["kernel_bw_gbps"]),
            )
            rec = {
                "total_kib": vc[0] // 1024,
                "per_peer_kib": vc[0] // 1024 // 56,
                "chunk_bytes": vc[1],
                "urma_24qp_acl": round(u24, 2),
                "urma_36qp_acl": round(u36, 2),
                "urma_48qp_acl": round(u48, 2),
                "mem_32c_acl": round(m32, 2),
                "mem_48c_acl": round(m48, 2),
                "mem_56c_acl": round(m56, 2),
                "best_mix_acl": round(float(ba["acl_bw_gbps"]), 2),
                "best_mix_pct": int(ba["target_mem_pct"]),
                "gain_vs_default_pct": round((float(ba["acl_bw_gbps"]) / a_def - 1.0) * 100.0, 2),
                "gain_vs_max_solo_pct": round((float(ba["acl_bw_gbps"]) / a_max - 1.0) * 100.0, 2),
                "best_mix_kern": round(float(bk["kernel_bw_gbps"]), 2),
                "best_mix_kern_pct": int(bk["target_mem_pct"]),
                "gain_kern_vs_max_solo_pct": round((float(bk["kernel_bw_gbps"]) / k_max - 1.0) * 100.0, 2),
                "best_urma_us": round(float(ba["urma_p50_us"]), 2),
                "best_mem_us": round(float(ba["mem_p50_us"]), 2),
            }
            for p_step in range(0, 101, 10):
                rec[f"mix_{p_step}pct_acl"] = round(float(d[p_step]["acl_bw_gbps"]), 2)
            w.writerow(rec)
    written.append(str(piv_csv))
    return written


def main() -> int:
    out_dir = Path.home() / "Desktop" / "clos_mix_bench_report"
    out_dir.mkdir(parents=True, exist_ok=True)
    rep_src = SCRIPT_DIR.parent / "reports"
    copied = []
    for p in sorted(rep_src.glob("*.md")):
        dst = out_dir / p.name
        shutil.copy2(p, dst)
        copied.append({"file": str(dst), "bytes": dst.stat().st_size})
    csvs = fetch_585_csv(out_dir)
    for c in csvs:
        copied.append({"file": c, "bytes": Path(c).stat().st_size})
    print(json.dumps({"ok": True, "dir": str(out_dir), "files": copied}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
