#!/usr/bin/env python3
"""Generic silent-SSH collector for Stage 2 cross-SP run logs, captures, clocks, and post-idle check."""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

INSPECT_PY = """import json, os, re, struct, subprocess, sys
from pathlib import Path
run_dir = Path(sys.argv[1])
log_name = sys.argv[2]
lp = run_dir / "logs" / log_name
txt = lp.read_text(encoding="utf-8", errors="replace") if lp.is_file() else ""
ls = txt.splitlines()
losses = {}
times = []
for l in ls:
    m = re.search(r"iteration\\s+(\\d+)\\s*/", l)
    ml = re.search(r"lm loss\\s*:\\s*([0-9.eE+-]+)", l)
    mt = re.search(r"elapsed time per iteration \\(ms\\)\\s*:\\s*([0-9.eE+-]+)", l)
    if m and ml: losses[m.group(1)] = ml.group(1)
    if m and mt: times.append(float(mt.group(1)))
skips = ("environ:", "LD_PRELOAD", "tilexr_capture_dir", "tilexr_enabled", "tilexr_probe", "data_path", "sys.path", "FutureWarning")
keys = ("TileXR", "tilexr_", "IBV_DRIVERS", "RDMA", "rdma_ndr", "rdma_nda", "Host NDR", "libhrn5", "hrn5_", "fallback", "NDR", "NDA", "FunctionLoader", "ERROR", "ERR99999", "Error:", "Exception")
txr = [l.strip()[:220] for l in ls if any(k in l for k in keys) and not any(s in l for s in skips)]
cap = run_dir / "capture"
ranks = sorted(p.name for p in cap.iterdir() if p.is_dir() and p.name.startswith("rank")) if cap.is_dir() else []
clocks = {}
bins_info = {}
for rn in ("rank0", "rank1", "rank7", "rank8", "rank9", "rank15"):
    cj = cap / rn / "clock.json"
    if cj.is_file():
        d = json.loads(cj.read_text(encoding="utf-8"))
        clocks[rn] = {
            "error_ns": d.get("error_ns"),
            "reference": d.get("reference"),
            "timings_ns": d.get("timings_ns", {}),
            "domains": [{k: dm.get(k) for k in ("level", "leader", "transport", "backend", "error_ns", "create_ns", "measure_ns", "destroy_ns")} for dm in d.get("domains", [])],
        }
    bs = list((cap / rn).glob("hccl_probe.*.bin")) if (cap / rn).is_dir() else []
    if bs:
        raw = bs[0].read_bytes()
        hv, hl = struct.unpack_from("<HH", raw, 8) if len(raw) >= 12 else (-1, -1)
        bins_info[rn] = {"size": len(raw), "magic": raw[:8].decode("ascii", "replace"), "ver": hv, "hdr": hl}
# Check analyze-hccl & compact stats when all 16 ranks present
merged = None
if len(ranks) == 16:
    from tilexr_straggler import hccl_probe_compact as hpc
    closed_all, dropped, tbytes, tops = True, 0, 0, 0
    shifts = set()
    for r in range(16):
        bs = sorted((cap / f"rank{r}").glob("hccl_probe.*.bin"))
        if len(bs) != 1:
            closed_all = False; continue
        tbytes += bs[0].stat().st_size
        _, _, recs, st = hpc.read_compact(bs[0])
        shifts.add(st.get("time_shift"))
        if not st.get("closed"): closed_all = False
        dropped += int(st.get("dropped") or 0)
        tops += len(recs)
    an = subprocess.run(["tilexr-straggler", "analyze-hccl", str(cap), "--minimum-ns", "10000", "--marker-noise-ns", "1000"], capture_output=True, text=True, timeout=180)
    pf_p = run_dir / "merged.perfetto.json"
    pf = subprocess.run(["tilexr-straggler", "export-perfetto", str(cap), "--output", str(pf_p)], capture_output=True, text=True, timeout=180)
    pf_ok, pf_sz, pf_ev = False, 0, 0
    if pf.returncode == 0 and pf_p.is_file():
        pf_sz = pf_p.stat().st_size
        obj = json.loads(pf_p.read_text(encoding="utf-8"))
        pf_ok = isinstance(obj, dict) and "traceEvents" in obj
        pf_ev = len(obj.get("traceEvents", [])) if pf_ok else 0
    merged = {
        "closed_all": closed_all, "dropped": dropped, "shifts": sorted(x for x in shifts if x is not None),
        "total_bytes": tbytes, "total_ops": tops, "b_per_op": round(tbytes / tops, 3) if tops else None,
        "analyze_rc": an.returncode, "analyze_status": json.loads(an.stdout).get("status") if an.returncode == 0 else None,
        "analyze_err": (an.stderr or "")[:200],
        "perfetto_rc": pf.returncode, "perfetto_valid": pf_ok, "perfetto_size": pf_sz, "perfetto_events": pf_ev,
    }
smi = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=10).stdout
idle = sum(1 for l in smi.splitlines() if "No running processes found in NPU" in l)
me = os.getpid()
left = []
for p in os.listdir("/proc"):
    if not p.isdigit() or int(p) == me: continue
    try: c = open(f"/proc/{p}/cmdline", "rb").read().decode("utf-8", "replace")
    except OSError: continue
    if any(k in c for k in ("pretrain_omni", "launch_omni", "torchrun")): left.append(int(p))
print("BI")
print(json.dumps({
    "host": os.uname().nodename, "log_exists": lp.is_file(), "lines": len(ls),
    "losses": losses, "times_ms": times, "txr_count": len(txr), "txr_sample": txr[:20],
    "tail": txt[-600:], "ranks_count": len(ranks), "ranks": ranks[:20],
    "clocks": clocks, "bins_sample": bins_info, "merged": merged, "idle": idle, "leftover": left,
}))
print("EI")
"""


def _clean(text: object, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        opts = [
            "-F", "none", "-T", "-i", args["key_path"],
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR",
        ]
        res = {}
        rc = subprocess.run(
            [ssh_bin] + opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}", f"python3 -B - {shlex.quote(args['c_run'])} node0.log"],
            input=INSPECT_PY.encode("utf-8"), capture_output=True, timeout=260, creationflags=NO_WIN,
        )
        cso = rc.stdout.decode("utf-8", "replace").replace("\r", "")
        res["worker0"] = json.loads(cso.split("BI\n", 1)[1].split("EI", 1)[0].strip()) if "BI\n" in cso and "EI" in cso else {"rc": rc.returncode, "err": _clean(rc.stderr.decode("utf-8", "replace"), 300)}
        rp = subprocess.run(
            [ssh_bin] + opts + ["-p", str(int(args["peer_port"])), f"{args['peer_user']}@{args['entry_host']}", f"python3 -B - {shlex.quote(args['p_run'])} node1.log"],
            input=INSPECT_PY.encode("utf-8"), capture_output=True, timeout=90, creationflags=NO_WIN,
        )
        pso = rp.stdout.decode("utf-8", "replace").replace("\r", "")
        res["peer"] = json.loads(pso.split("BI\n", 1)[1].split("EI", 1)[0].strip()) if "BI\n" in pso and "EI" in pso else {"rc": rp.returncode, "err": _clean(rp.stderr.decode("utf-8", "replace"), 300)}
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
