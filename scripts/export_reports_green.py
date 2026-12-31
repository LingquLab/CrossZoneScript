#!/usr/bin/env python3
"""Export complete 855-case in-kernel-profile reports and Chinese-header CSVs to green Desktop."""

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


def fetch_855_csvs(out_dir: Path) -> list[str]:
    key = str(Path.home() / ".ssh" / "public_huabei3_fp8.pem")
    proxy = (
        f'ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null '
        f'-i "{key}" -p {SSH_PORT} -W %h:%p {ENTRY}'
    )
    remote_py = f'''import json, pathlib
root = pathlib.Path('{RUN_ROOT}')
subs = [
    ('mix_24u_32m', 'mix_24u_32m'),
    ('urma_36qp', 'urma_36qp'),
    ('urma_48qp', 'urma_48qp'),
    ('mem_48c', 'mem_48c'),
    ('mem_56c', 'mem_56c'),
    ('large_mix_24u_32m', 'mix_24u_32m'),
    ('large_urma_36qp', 'urma_36qp'),
    ('large_urma_48qp', 'urma_48qp'),
    ('large_mem_48c', 'mem_48c'),
    ('large_mem_56c', 'mem_56c'),
]
print('===JSONL===')
for sub, norm in subs:
    p = root / sub / 'node0' / 'rank0.log'
    if not p.is_file():
        continue
    for ln in p.read_text(encoding='utf-8', errors='replace').splitlines():
        if ln.startswith('BENCH_RESULT '):
            d = json.loads(ln[13:])
            d['run_dir'] = sub
            d['run_group'] = norm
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
        timeout=60,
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
    # 1) Full raw 855-case CSV
    raw_csv = out_dir / "all_855_results.csv"
    fields = ["run_dir", "run_group"] + [f for f in rows[0].keys() if f not in ("run_dir", "run_group")]
    with raw_csv.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    written.append(str(raw_csv))

    # 2) Chinese-header 57-row Master CSV (primary = in-kernel profile bandwidth GB/s/rank)
    by_grp: dict[str, dict[tuple[int, int], dict]] = {}
    curves: dict[tuple[int, int], dict[int, dict]] = {}
    for r in rows:
        vc = (int(r["total_bytes"]), int(r["chunk_bytes"]))
        grp = r["run_group"]
        if grp == "mix_24u_32m":
            curves.setdefault(vc, {})[int(r["target_mem_pct"])] = r
        else:
            by_grp.setdefault(grp, {})[vc] = r

    piv_csv = out_dir / "64P_CLOS全量汇总_核内打点版.csv"
    pct_cols = [f"混发_{p}%MEM_核内(GB/s)" for p in range(0, 101, 10)]
    piv_fields = [
        "场景量级",
        "单卡发送量(KiB)",
        "每Peer发送量(KiB)",
        "搬运粒度(B)",
        "纯URMA_24QP_核内(GB/s)",
        "纯URMA_36QP_核内(GB/s)",
        "纯URMA_48QP_核内(GB/s)",
        "纯MEM_32核_核内(GB/s)",
        "纯MEM_48核_核内(GB/s)",
        "纯MEM_56核_核内(GB/s)",
        "混发最佳_核内(GB/s)",
        "混发最佳MEM占比(%)",
        "相对默认单通路增幅(%)",
        "相对最强单通路净增幅(%)",
        "最佳点URMA核内耗时(us)",
        "最佳点MEM核内耗时(us)",
        "混发最佳_ACL参考(GB/s)",
    ] + pct_cols

    with piv_csv.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=piv_fields)
        w.writeheader()
        for vc in sorted(curves.keys()):
            d = curves[vc]
            r0, r100 = d[0], d[100]
            mix = [d[p] for p in range(10, 100, 10)]
            bk = max(mix, key=lambda x: float(x["kernel_bw_gbps"]))
            ba = max(mix, key=lambda x: float(x["acl_bw_gbps"]))
            u24 = float(r0["kernel_bw_gbps"])
            u36 = float(by_grp["urma_36qp"][vc]["kernel_bw_gbps"])
            u48 = float(by_grp["urma_48qp"][vc]["kernel_bw_gbps"])
            m32 = float(r100["kernel_bw_gbps"])
            m48 = float(by_grp["mem_48c"][vc]["kernel_bw_gbps"])
            m56 = float(by_grp["mem_56c"][vc]["kernel_bw_gbps"])
            k_def = max(u24, m32)
            k_max = max(u24, u36, u48, m32, m48, m56)
            vol_kib = vc[0] // 1024
            tier = "Decode(<=31.5MiB)" if vol_kib <= 32256 else "Prefill/训练(>=49MiB)"
            rec = {
                "场景量级": tier,
                "单卡发送量(KiB)": vol_kib,
                "每Peer发送量(KiB)": vol_kib // 56,
                "搬运粒度(B)": vc[1],
                "纯URMA_24QP_核内(GB/s)": round(u24, 2),
                "纯URMA_36QP_核内(GB/s)": round(u36, 2),
                "纯URMA_48QP_核内(GB/s)": round(u48, 2),
                "纯MEM_32核_核内(GB/s)": round(m32, 2),
                "纯MEM_48核_核内(GB/s)": round(m48, 2),
                "纯MEM_56核_核内(GB/s)": round(m56, 2),
                "混发最佳_核内(GB/s)": round(float(bk["kernel_bw_gbps"]), 2),
                "混发最佳MEM占比(%)": int(bk["target_mem_pct"]),
                "相对默认单通路增幅(%)": round((float(bk["kernel_bw_gbps"]) / k_def - 1.0) * 100.0, 2),
                "相对最强单通路净增幅(%)": round((float(bk["kernel_bw_gbps"]) / k_max - 1.0) * 100.0, 2),
                "最佳点URMA核内耗时(us)": round(float(bk["urma_p50_us"]), 2),
                "最佳点MEM核内耗时(us)": round(float(bk["mem_p50_us"]), 2),
                "混发最佳_ACL参考(GB/s)": round(float(ba["acl_bw_gbps"]), 2),
            }
            for p_step in range(0, 101, 10):
                rec[f"混发_{p_step}%MEM_核内(GB/s)"] = round(float(d[p_step]["kernel_bw_gbps"]), 2)
            w.writerow(rec)
    written.append(str(piv_csv))
    return written


def main() -> int:
    out_dir = Path.home() / "Desktop" / "clos_mix_bench_report"
    out_dir.mkdir(parents=True, exist_ok=True)
    rep_src = SCRIPT_DIR.parent / "reports"
    copied = []
    # Copy main Chinese-header in-kernel report with clean Chinese filename
    src_main = rep_src / "64P_CLOS_kernel_report.md"
    if src_main.is_file():
        dst_main = out_dir / "64P_CLOS全量测试报告_核内打点版.md"
        shutil.copy2(src_main, dst_main)
        copied.append({"file": str(dst_main), "bytes": dst_main.stat().st_size})
    csvs = fetch_855_csvs(out_dir)
    for c in csvs:
        copied.append({"file": c, "bytes": Path(c).stat().st_size})
    print(json.dumps({"ok": True, "dir": str(out_dir), "files": copied}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
