#!/usr/bin/env python3
"""Generic silent-SSH analyzer for A1/C/A2 per-step latency breakdown and peer notebook readiness."""

from __future__ import annotations

import argparse
import base64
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

REMOTE_AN = """import base64, json, re, statistics
from pathlib import Path
cfg = json.loads(base64.b64decode(CFG_B64).decode("utf-8"))
rr = Path(cfg["run_root"])
def parse_steps(tag):
    out = {}
    for p in sorted((rr / tag / "logs").glob("node*.log")):
        txt = p.read_text(encoding="utf-8", errors="replace")
        for ln in txt.splitlines():
            m_it = re.search(r"iteration\\s+(\\d+)\\s*/\\s*(\\d+)", ln)
            m_t = re.search(r"elapsed time per iteration \\(ms\\)\\s*:\\s*([0-9.eE+-]+)", ln)
            if m_it and m_t:
                out[int(m_it.group(1))] = float(m_t.group(1))
        if out:
            return out, p.name
    return out, ""

a1, f1 = parse_steps("A1")
cc, fc = parse_steps("C")
a2, f2 = parse_steps("A2")
every = int(cfg.get("every", 10))
def stats(d, pred):
    vals = [v for k, v in sorted(d.items()) if pred(k)]
    if not vals:
        return None
    s = sorted(vals)
    return {
        "n": len(vals),
        "mean": round(statistics.mean(vals), 3),
        "median": round(statistics.median(vals), 3),
        "p90": round(s[int(0.9 * (len(s) - 1))], 3),
        "min": round(s[0], 3),
        "max": round(s[-1], 3),
        "stdev": round(statistics.stdev(vals), 3) if len(vals) > 1 else 0.0,
    }

def pct(c_s, a1_s, a2_s):
    if not (c_s and a1_s and a2_s):
        return None
    bm = 0.5 * (a1_s["mean"] + a2_s["mean"])
    bmed = 0.5 * (a1_s["median"] + a2_s["median"])
    return {
        "mean_pct": round((c_s["mean"] - bm) / bm * 100.0, 4),
        "median_pct": round((c_s["median"] - bmed) / bmed * 100.0, 4),
        "delta_mean_ms": round(c_s["mean"] - bm, 3),
        "delta_median_ms": round(c_s["median"] - bmed, 3),
    }

preds = {
    "all": lambda k: True,
    "steady_gt5": lambda k: k > 5,
    "steady_gt10": lambda k: k > 10,
    "sampled": lambda k: k > 5 and k % every == 0,
    "nonsampled": lambda k: k > 5 and k % every != 0,
}
bk = {}
for name, pr in preds.items():
    sa1, sc, sa2 = stats(a1, pr), stats(cc, pr), stats(a2, pr)
    bk[name] = {"A1": sa1, "C": sc, "A2": sa2, "overhead": pct(sc, sa1, sa2)}

# Check raw C step diffs around sampled steps (step k vs k-1, k+1)
sample_rows = []
for k in (1, 2, 5, 6, 9, 10, 11, 20, 21, 50, 51, 90, 99, 100):
    if k in a1 and k in cc and k in a2:
        sample_rows.append([k, a1[k], cc[k], a2[k]])

# Check C logs for any native TileXR / clock / error / warning / probe lines
native_hits = []
for p in sorted((rr / "C" / "logs").glob("node*.log")):
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        if any(tok in ln for tok in ("TileXR", "LD_PRELOAD", "clock", "rdma", "hrn5", "IBV", "hccl_probe", "FunctionLoader", "ERROR", "WARN")):
            if "FutureWarning" in ln or "environ:" in ln or "tilexr_capture_dir" in ln or "tilexr_enabled" in ln or "tilexr_probe" in ln or "sys.path" in ln or "Gloo process groups" in ln:
                continue
            native_hits.append(f"{p.name}: {ln.strip()[:180]}")

# Also check clock.json domain summary for rank0 & rank8 (cross-node same-SP)
c0 = json.loads((rr / "C/capture/rank0/clock.json").read_text(encoding="utf-8"))
c8 = json.loads((rr / "C/capture/rank8/clock.json").read_text(encoding="utf-8"))
c0_info = {k: c0.get(k) for k in ("error_ns", "reference", "frequency", "timings_ns")}
c0_info["domains"] = [{k: d.get(k) for k in ("level", "leader", "transport", "backend", "error_ns", "create_ns", "measure_ns", "destroy_ns")} for d in c0.get("domains", [])]
c8_info = {k: c8.get(k) for k in ("error_ns", "reference")}
c8_info["domains"] = [{k: d.get(k) for k in ("level", "leader", "transport", "backend", "error_ns")} for d in c8.get("domains", [])]

# Check exact step 1..100 raw max/outliers in C vs A1/A2
outliers_c = sorted([(v, k) for k, v in cc.items() if k > 5], reverse=True)[:8]
outliers_a1 = sorted([(v, k) for k, v in a1.items() if k > 5], reverse=True)[:8]
outliers_a2 = sorted([(v, k) for k, v in a2.items() if k > 5], reverse=True)[:8]

# Also check worker-0 env for cross-SP physical identity clues
import os, subprocess
sp_env = {k: os.environ.get(k) for k in ("HCCL_LOGIC_SUPERPOD_ID", "SUPER_POD_ID", "PAAS_POD_ID", "SERVER_ID", "VC_WORKER_NUM")}
ip_eth = subprocess.run(["ip", "-4", "-o", "addr", "show", "up"], capture_output=True, text=True, timeout=8).stdout.strip().splitlines()
out = {
    "files": {"A1": f1, "C": fc, "A2": f2},
    "breakdown": bk,
    "sample_rows": sample_rows,
    "outliers": {"A1": outliers_a1, "C": outliers_c, "A2": outliers_a2},
    "native_hits_count": len(native_hits),
    "native_hits_sample": native_hits[:18],
    "c0": c0_info,
    "c8": c8_info,
    "w0_sp_env": sp_env,
    "w0_ips": [l[:100] for l in ip_eth[:10]],
}
print("BEGIN_AF")
print(json.dumps(out, ensure_ascii=True, separators=(",", ":")))
print("END_AF")
"""

PEER_PY = """import base64, json, os, subprocess
from pathlib import Path
pcfg = json.loads(base64.b64decode(PCFG_B64).decode("utf-8"))
smi = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=12).stdout
idle = sum(1 for l in smi.splitlines() if "No running processes found in NPU" in l)
sp_env = {k: os.environ.get(k) for k in ("HCCL_LOGIC_SUPERPOD_ID", "SUPER_POD_ID", "PAAS_POD_ID", "SERVER_ID")}
cann = sorted(p.name for p in Path("/usr/local/Ascend").iterdir() if p.name.startswith("cann-")) if Path("/usr/local/Ascend").is_dir() else []
ip_eth = subprocess.run(["ip", "-4", "-o", "addr", "show", "up"], capture_output=True, text=True, timeout=8).stdout.strip().splitlines()
board = subprocess.run(["npu-smi", "info", "-t", "board", "-i", "0"], capture_output=True, text=True, timeout=8).stdout.splitlines()[:12]
w_ok = {
    "wheel": Path(pcfg["peer_wheel"]).is_file(),
    "pangu_tgz": Path(pcfg["peer_pangu_tgz"]).is_file(),
}
py_chk = subprocess.run(
    ["bash", "-lc", "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; python3 -c \\"import torch, torch_npu, cann_ops_nn; print(torch.__version__, torch_npu.__version__, hasattr(torch.ops.cann_ops_nn, 'swiglu_group'))\\""],
    capture_output=True, text=True, timeout=25,
)
print("BP")
print(json.dumps({
    "idle": idle, "sp_env": sp_env, "cann": cann,
    "ips": [l[:100] for l in ip_eth[:10]], "board": [l.strip()[:80] for l in board],
    "assets": w_ok,
    "cann922_rc": py_chk.returncode,
    "cann922_out": (py_chk.stdout or "").strip()[-200:],
    "cann922_err": (py_chk.stderr or "").strip()[-200:],
}))
print("EP")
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
        base_opts = [
            "-F", "none", "-T", "-i", args["key_path"],
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR",
        ]
        cfg_b64 = base64.b64encode(json.dumps({
            "run_root": args["run_root"],
            "every": int(args.get("every", 10)),
        }).encode("utf-8")).decode("ascii")
        code = f"CFG_B64={cfg_b64!r}\n" + REMOTE_AN
        p = subprocess.run(
            [ssh_bin] + base_opts + ["-p", str(int(args["entry_port"])), f"root@{args['entry_host']}", "python3 -B -"],
            input=code.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN,
        )
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        res = {}
        if "BEGIN_AF" in so and "END_AF" in so:
            res["r1"] = json.loads(so.split("BEGIN_AF", 1)[1].split("END_AF", 1)[0].strip())
        else:
            res["r1_err"] = {"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 400)}
        if args.get("peer_port"):
            pcfg_b64 = base64.b64encode(json.dumps({
                "peer_wheel": args["peer_wheel"],
                "peer_pangu_tgz": args["peer_pangu_tgz"],
            }).encode("utf-8")).decode("ascii")
            pcode = f"PCFG_B64={pcfg_b64!r}\n" + PEER_PY
            pr = subprocess.run(
                [ssh_bin] + base_opts + ["-p", str(int(args["peer_port"])), f"{args.get('peer_user', 'ma-user')}@{args['entry_host']}", "python3 -B -"],
                input=pcode.encode("utf-8"), capture_output=True, timeout=45, creationflags=NO_WIN,
            )
            pso = pr.stdout.decode("utf-8", "replace").replace("\r", "")
            if "BP\n" in pso and "EP" in pso:
                res["peer"] = json.loads(pso.split("BP\n", 1)[1].split("EP", 1)[0].strip())
            else:
                res["peer_err"] = {"rc": pr.returncode, "err": _clean(pr.stderr.decode("utf-8", "replace"), 300)}
        sys.stdout.write(json.dumps(res, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
