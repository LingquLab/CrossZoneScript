#!/usr/bin/env python3
"""Read-only diagnostic of v0.2.11 L1 analyze_domain_batch false positive and L2 32P min OWD outlier."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

REMOTE_PY = r'''import json, statistics, sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
from tilexr_straggler.link_analysis import _layer_edges_and_skew, _percentile, _server_matrix, _slow_edges, analyze_domain_batch
from tilexr_straggler.link_topology import LAYER_16P_ALIGNED, LAYER_32P, LAYER_8P_FM, LAYER_8P_FM_CLOS, LinkDomainPlan

def diag_run(meta_dir: str, pick_step: int):
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(meta_dir).glob("rank*.json"))]
    r0 = next(r for r in recs if r.get("domain_rank") == 0)
    p = r0["plan"]
    plan = LinkDomainPlan(p["pod"], p["domain_id"], 0, p["domain_size"],
                          tuple(p["domain_global_ranks"]), tuple(p["server_of_dr"]), tuple(p["chassis_of_dr"]), (), ())
    reps = [s for r in recs for s in r.get("summaries", []) if s.get("step") == pick_step]
    meta, edges_by_layer, skew_by_layer = _layer_edges_and_skew(reps)
    healthy_ref = None
    for lid, edges in edges_by_layer.items():
        if meta[lid]["layer_kind"] in (LAYER_8P_FM, LAYER_8P_FM_CLOS, LAYER_16P_ALIGNED):
            p25 = _percentile(list(edges.values()), 0.25)
            healthy_ref = p25 if healthy_ref is None else min(healthy_ref, p25)
    layers_dbg = {}
    for lid, edges in sorted(edges_by_layer.items()):
        nm = meta[lid]["name"]
        vals = sorted(edges.values())
        use_ref = healthy_ref if meta[lid]["layer_kind"] == LAYER_32P or meta[lid]["cross_chassis"] else None
        slow, base, all_slow = _slow_edges(edges, slow_ratio=1.35, min_excess_ns=200_000.0, ref_owd_ns=use_ref)
        entry = {
            "n_edges": len(vals),
            "p25_us": round(_percentile(vals, 0.25) / 1e3, 1),
            "med_us": round(statistics.median(vals) / 1e3, 1),
            "p75_us": round(_percentile(vals, 0.75) / 1e3, 1),
            "p95_us": round(_percentile(vals, 0.95) / 1e3, 1),
            "max_us": round(vals[-1] / 1e3, 1),
            "min_us": round(vals[0] / 1e3, 1),
            "used_ref_us": round(use_ref / 1e3, 1) if use_ref else None,
            "base_us": round(base / 1e3, 1),
            "thresh_us": round(max(base * 1.35, base + 200_000.0) / 1e3, 1),
            "slow_edge_n": len(slow),
            "all_slow": all_slow,
        }
        if meta[lid]["layer_kind"] == LAYER_32P:
            smat = _server_matrix(edges, plan.server_of_domain_rank)
            sslow, sbase, sall = _slow_edges(smat, slow_ratio=1.35, min_excess_ns=200_000.0, ref_owd_ns=healthy_ref)
            sv = sorted(smat.values())
            entry["smat_range_us"] = [round(sv[0]/1e3, 1), round(statistics.median(sv)/1e3, 1), round(sv[-1]/1e3, 1)] if sv else []
            entry["smat_slow_n"] = len(sslow)
            entry["smat_base_us"] = round(sbase / 1e3, 1)
            entry["smat_all_slow"] = sall
            if slow:
                entry["top_slow_us"] = [round(v / 1e3, 1) for _, _, v in sorted(slow, key=lambda x: -x[2])[:3]]
            low = [(s, d, v) for (s, d), v in edges.items() if v < 1500_000.0]
            entry["low_lt1500_n"] = len(low)
            if low:
                entry["low_sample"] = [[s, d, round(v / 1e3, 1)] for s, d, v in sorted(low, key=lambda x: x[2])[:5]]
        layers_dbg[nm] = entry
    skew_max = {meta[lid]["name"]: round(max(abs(x) for x in sk.values()) / 1e3, 1) for lid, sk in skew_by_layer.items() if sk}
    verdict = analyze_domain_batch(plan, reps)
    verdict_r2 = analyze_domain_batch(plan, reps, slow_ratio=2.0)
    return {
        "step": pick_step,
        "healthy_ref_us": round(healthy_ref / 1e3, 1) if healthy_ref else None,
        "skew_max_us": skew_max,
        "layers": layers_dbg,
        "v_def": [verdict["healthy"], verdict["fault_class"], verdict["evidence"]],
        "v_r2": [verdict_r2["healthy"], verdict_r2["fault_class"], verdict_r2["evidence"]],
    }

out = {
    "l1_s6": diag_run(cfg["l1_meta"], 6),
    "l2_s6": diag_run(cfg["l2_meta"], 6),
    "l2_s16": diag_run(cfg["l2_meta"], 16),
    "l1_env0": Path(cfg["l1_env0"]).read_text().splitlines() if Path(cfg["l1_env0"]).is_file() else [],
    "l2_env0": Path(cfg["l2_env0"]).read_text().splitlines() if Path(cfg["l2_env0"]).is_file() else [],
}
print("BD"); print(json.dumps(out, separators=(",", ":"))); print("ED")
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
    py_bin = args["python_bin"]
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"{py_bin} -B - {shlex.quote(json.dumps(args['cfg']))}"],
        input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BD\n" in so and "\nED" in so:
        sys.stdout.write(so.split("BD\n", 1)[1].split("\nED", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": r.stderr.decode("utf-8", "replace")[-240:]}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
