#!/usr/bin/env python3
"""Read-only check of exact analyze-link CLI output format for F1/F2 and the 1 slow server-pair in F2 step 16."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

REMOTE_PY = r'''import json, shlex, subprocess, sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
py_dir = str(Path(cfg["python_bin"]).parent)

def run_al(seg_dir):
    r = subprocess.run(["bash", "-c", f"export PATH={shlex.quote(py_dir)}:$PATH; tilexr-straggler analyze-link {shlex.quote(seg_dir)}"], capture_output=True, text=True, timeout=30)
    so = (r.stdout or "").replace("\r", "")
    # Find JSON start in case a header/notice line precedes it
    idx = so.find("{")
    parsed = None
    if idx >= 0:
        try:
            parsed = json.loads(so[idx:])
        except Exception as e:
            parsed = {"jerr": str(e)}
    dom0 = (parsed.get("domains") or [{}])[0] if isinstance(parsed, dict) else {}
    return {
        "rc": r.returncode,
        "prefix": so[:idx][:120] if idx > 0 else "",
        "status": parsed.get("status") if isinstance(parsed, dict) else None,
        "healthy": parsed.get("healthy") if isinstance(parsed, dict) else None,
        "n_present": len(dom0.get("present_ranks") or []),
        "fault_class": (dom0.get("analysis") or {}).get("fault_class"),
        "suspects": (dom0.get("analysis") or {}).get("suspects"),
        "evidence": (dom0.get("analysis") or {}).get("evidence"),
    }

out = {
    "f1_s0": run_al(cfg["f1_cap"] + "/segments/" + cfg["f1_id"] + "/00000000"),
    "f1_s1": run_al(cfg["f1_cap"] + "/segments/" + cfg["f1_id"] + "/00000001"),
    "f1_s2": run_al(cfg["f1_cap"] + "/segments/" + cfg["f1_id"] + "/00000002"),
    "f2_s2": run_al(cfg["f2_cap"] + "/segments/" + cfg["f2_id"] + "/00000002"),
}

# Also get the 1 slow server pair value in F2 step 16 (single lookup, no tail chasing)
from tilexr_straggler.link_analysis import _layer_edges_and_skew, _server_matrix, _slow_edges
from tilexr_straggler.link_topology import LAYER_32P
files = sorted((Path(cfg["f2_cap"]) / "segments" / cfg["f2_id"] / "00000002").glob("host_*.link_summary.json"))
reps = []
srvs = None
for f in files:
    d = json.loads(f.read_text(encoding="utf-8"))
    if srvs is None:
        srvs = d["server_of_domain_rank"]
    reps.extend(d.get("ranks") or [])
meta, edges_by_layer, _ = _layer_edges_and_skew(reps)
lid32 = next(l for l, m in meta.items() if m["layer_kind"] == LAYER_32P)
smat = _server_matrix(edges_by_layer[lid32], srvs)
slow, base, _ = _slow_edges(smat, slow_ratio=1.35, min_excess_ns=200_000.0)
out["f2_s2_32p_smat"] = {
    "base_us": round(base / 1e3, 1),
    "thresh_us": round(max(base * 1.35, base + 200_000.0) / 1e3, 1),
    "all_pairs_us": sorted(round(v / 1e3, 1) for v in smat.values()),
    "slow_pairs": [[s[:8], d[:8], round(v / 1e3, 1), round(v / base, 3)] for s, d, v in slow],
}
print("BCHK"); print(json.dumps(out)); print("ECHK")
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
    find_cmd = (
        f"export PATH={Path(args['python_bin']).parent.as_posix()}:$PATH; "
        f"{args['python_bin']} -B -c \"import json; from pathlib import Path; "
        f"f1=[p.name for p in (Path({args['f1_cap']!r})/'segments').iterdir() if p.is_dir()][0]; "
        f"f2=[p.name for p in (Path({args['f2_cap']!r})/'segments').iterdir() if p.is_dir()][0]; "
        "print('FID='+f1+'|'+f2)\""
    )
    rf = subprocess.run([ssh_bin, *opts, f"root@{args['entry_host']}", find_cmd], capture_output=True, text=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    fline = next(l for l in rf.stdout.splitlines() if l.startswith("FID="))
    f1_id, f2_id = fline[4:].strip().split("|")
    cfg = {"python_bin": args["python_bin"], "f1_cap": args["f1_cap"], "f2_cap": args["f2_cap"], "f1_id": f1_id, "f2_id": f2_id}
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B - {shlex.quote(json.dumps(cfg))}"],
        input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BCHK\n" in so and "\nECHK" in so:
        sys.stdout.write(so.split("BCHK\n", 1)[1].split("\nECHK", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": r.stderr.decode("utf-8", "replace")[-240:]}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
