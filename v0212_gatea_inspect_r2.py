#!/usr/bin/env python3
"""Read-only inspector for Gate A r2 per-rank/per-round JSON outputs on shared SFS."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_PY = r'''import json, statistics, sys
from pathlib import Path

base = Path(sys.argv[1])
out = {}
for sc in ("s32", "s64"):
    od = base / sc / "out"
    if not od.is_dir():
        continue
    b_recs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(od.glob("b_r*.json"), key=lambda x: int(x.stem.split("_r")[1]))]
    a_recs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(od.glob("a_r*.json"), key=lambda x: int(x.stem.split("_r")[1]))]
    # Per-round median/max across ranks for B1 (20 rounds) and B2 (15 rounds)
    n_b1 = min(len(r["b1_kernel_ms"]) for r in b_recs)
    n_b2 = min(len(r["b2_kernel_ms"]) for r in b_recs)
    b1_by_rd = [{"rd": i, "med": round(statistics.median(r["b1_kernel_ms"][i] for r in b_recs), 3), "max": round(max(r["b1_kernel_ms"][i] for r in b_recs), 3)} for i in range(n_b1)]
    b2_by_rd = [{"rd": i, "med": round(statistics.median(r["b2_kernel_ms"][i] for r in b_recs), 3), "max": round(max(r["b2_kernel_ms"][i] for r in b_recs), 3)} for i in range(n_b2)]
    b2b_by_rd = [{"rd": i, "med": round(statistics.median(r["b2_batch_ms"][i] for r in b_recs), 3), "max": round(max(r["b2_batch_ms"][i] for r in b_recs), 3)} for i in range(n_b2)]
    n_a = min(len(r["lat_ms"]) for r in a_recs)
    a_by_rd = [{"rd": i, "med": round(statistics.median(r["lat_ms"][i] for r in a_recs), 3), "max": round(max(r["lat_ms"][i] for r in a_recs), 3)} for i in range(n_a)]
    # VRAM outliers
    a_vram_out = [{"r": r["rank"], "comm": r["vram_comm_mib"], "excl": r["vram_total_excl_user_mib"], "leak": r["leak_mib"]} for r in a_recs if abs(r["leak_mib"]) > 30.0 or r["vram_total_excl_user_mib"] > 200.0 or r["vram_total_excl_user_mib"] < 0.0][:12]
    b_vram_out = [{"r": r["rank"], "cold": r["vram_cold_delta_mib"], "freed": r["vram_cold_freed_mib"], "rt": r["vram_rt_once_mib"], "warm": r["vram_delta_mib"], "leak": r["leak_mib"]} for r in b_recs if abs(r["leak_mib"]) > 5.0 or r["vram_delta_mib"] > 90.0 or r["vram_delta_mib"] < 60.0][:12]
    # Negative OWD ranks
    neg_ranks = [{"r": r["rank"], "neg": r["cal_owd_neg"], "min_us": r["cal_owd_min_us"], "med_us": r["cal_owd_med_us"], "off": r["local_off_cycles"]} for r in b_recs if r["cal_owd_neg"] > 0]
    b1_c0 = [round(r["b1_call_batch_ms"][0], 2) for r in b_recs]
    b1_c1 = [round(r["b1_call_batch_ms"][1], 2) for r in b_recs] if len(b_recs[0]["b1_call_batch_ms"]) > 1 else []
    # Check inter-node vs intra-node peer medians for negative ranks
    neg_peers = {}
    for nr in neg_ranks[:8]:
        rec = next(x for x in b_recs if x["rank"] == nr["r"])
        ps = sorted(((float(v), int(k)) for k, v in rec["peer_cal_med_us"].items()))
        neg_peers[str(nr["r"])] = {"low5": ps[:5], "high3": ps[-3:]}
    out[sc] = {
        "a_by_rd": a_by_rd,
        "b1_by_rd": b1_by_rd,
        "b2_by_rd": b2_by_rd,
        "b2b_by_rd": b2b_by_rd,
        "b1_c0_min_med_max": [min(b1_c0), round(statistics.median(b1_c0), 2), max(b1_c0)],
        "b1_c1_min_med_max": [min(b1_c1), round(statistics.median(b1_c1), 2), max(b1_c1)] if b1_c1 else [],
        "a_vram_outliers_n": sum(1 for r in a_recs if abs(r["leak_mib"]) > 30.0 or r["vram_total_excl_user_mib"] > 200.0 or r["vram_total_excl_user_mib"] < 0.0),
        "a_vram_outliers": a_vram_out,
        "b_vram_outliers_n": sum(1 for r in b_recs if abs(r["leak_mib"]) > 5.0 or r["vram_delta_mib"] > 90.0 or r["vram_delta_mib"] < 60.0),
        "b_vram_outliers": b_vram_out,
        "neg_ranks": neg_ranks,
        "neg_peers": neg_peers,
        "b1_call0_mean_ms": round(statistics.mean(x for r in b_recs for x in r["b1_kernel_ms"][:10]), 3),
        "b1_call1_mean_ms": round(statistics.mean(x for r in b_recs for x in r["b1_kernel_ms"][10:20]), 3) if n_b1 >= 20 else None,
        "b1_call0_wire_gbps": round((1 << 30) / (statistics.mean(x for r in b_recs for x in r["b1_kernel_ms"][:10]) * 1e6), 3),
        "b1_call1_wire_gbps": round((1 << 30) / (statistics.mean(x for r in b_recs for x in r["b1_kernel_ms"][10:20]) * 1e6), 3) if n_b1 >= 20 else None,
    }
print("BI")
print(json.dumps(out))
print("EI")
'''

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
    ]
    r = subprocess.run(
        [ssh_bin, *opts, f"{args.get('user', 'ma-user')}@{args['entry_host']}", f"python3 -B - {args['run_root']}"],
        input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BI\n" in so and "\nEI" in so:
        sys.stdout.write(so.split("BI\n", 1)[1].split("\nEI", 1)[0].strip() + "\n")
    else:
        err = CTRL_RE.sub("?", r.stderr.decode("utf-8", "replace").replace("\r", ""))[:300]
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": err}) + "\n")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
