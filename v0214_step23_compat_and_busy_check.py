#!/usr/bin/env python3
"""Pure-CPU Step 2.3 flat v0.2.13 compat replay + read-only npu-smi busy process inspection (zero NPU touch, zero preemption)."""

from __future__ import annotations

import argparse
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

REMOTE_PY = r'''#!/usr/bin/env python3
import json, os, shutil, subprocess, sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
py_bin = cfg["python_bin"]
whl = Path(cfg["whl_path"])
ov = Path(cfg["tmp_ov"])

# Read-only npu-smi process lines on entry node
smi = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=15).stdout
proc_lines = [l.rstrip()[:110] for l in smi.splitlines() if "No running" in l or "Process id" in l or "0                         |" in l or "1                         |" in l or ("|" in l and "NA" not in l and "Ascend950" not in l and "===" not in l and "---" not in l and "Health" not in l and "NPU " not in l and "Version" not in l and "Chip" not in l and "Bus-Id" not in l)][:20]
idle = sum(1 for l in smi.splitlines() if "No running processes found in NPU" in l)
out = {"host": os.uname().nodename.split(".")[0], "idle": idle, "smi_proc_tail": proc_lines}

if cfg.get("run_compat"):
    compat = {}
    try:
        if ov.exists():
            shutil.rmtree(ov)
        ov.mkdir(parents=True, exist_ok=True)
        pr = subprocess.run([py_bin, "-m", "pip", "install", "--no-deps", "--upgrade", "--target", str(ov), str(whl)], capture_output=True, text=True, timeout=120)
        compat["pip_rc"] = pr.returncode
        bin_dir = ov / "bin"
        bin_dir.mkdir(exist_ok=True)
        cli_exe = bin_dir / "tilexr-straggler"
        cli_exe.write_text(f"#!{py_bin}\nimport sys\nfrom tilexr_straggler.cli import main\nraise SystemExit(main())\n", encoding="utf-8")
        cli_exe.chmod(0o755)
        env = dict(os.environ)
        env["ASCEND_VISIBLE_DEVICES"] = ""
        env["CUDA_VISIBLE_DEVICES"] = ""
        env["PYTHONPATH"] = f"{ov}:" + env.get("PYTHONPATH", "")
        env["LD_LIBRARY_PATH"] = f"{ov/'tilexr_straggler/lib'}:" + env.get("LD_LIBRARY_PATH", "")
        sr = Path(cfg["compat_segments_root"])
        segs = sorted(sd for ident in sr.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())
        compat["segs_found"] = [s.name for s in segs]
        if len(segs) >= 2:
            sd0, sd1 = segs[0], segs[1]
            rs = subprocess.run([str(cli_exe), "summarize-segment", str(sd1)], env=env, capture_output=True, text=True, timeout=60)
            rl = subprocess.run([str(cli_exe), "analyze-link", str(sd1), "--baseline-segment", str(sd0)], env=env, capture_output=True, text=True, timeout=90)
            rh = subprocess.run([str(cli_exe), "analyze-hccl", str(sd1), "--ranks", "0", "1", "2", "3", "4", "5", "6", "7", "--minimum-ns", "1000000", "--marker-noise-ns", "10000"], env=env, capture_output=True, text=True, timeout=120)
            compat.update({
                "ok": (rs.returncode == 0 and rl.returncode == 0 and rh.returncode == 0),
                "summ_rc": rs.returncode, "link_rc": rl.returncode, "hccl_rc": rh.returncode,
            })
            if rs.returncode == 0:
                sj = json.loads(rs.stdout)
                compat["summ"] = {
                    "n_node_summaries": sj.get("n_node_summaries"),
                    "link_domains": len(((sj.get("link_check") or {}).get("domains") or [])),
                    "link_healthy": (sj.get("link_check") or {}).get("healthy"),
                    "elapsed_ms": round((sj.get("elapsed_ns") or 0) / 1e6, 2),
                }
            else:
                compat["summ_err"] = (rs.stderr or "")[-140:]
            if rl.returncode == 0:
                lj = json.loads(rl.stdout)
                compat["link"] = {
                    "healthy": lj.get("healthy"),
                    "status": lj.get("status"),
                    "baseline_mode": ((lj.get("domains") or [{}])[0].get("analysis") or {}).get("evidence", {}).get("baseline_mode"),
                }
            if rh.returncode == 0:
                hj = json.loads(rh.stdout)
                compat["hccl"] = {"status": hj.get("status"), "selected_ranks": hj.get("selected_ranks"), "missing_clock_ranks": hj.get("missing_clock_ranks")}
    finally:
        shutil.rmtree(ov, ignore_errors=True)
    out["compat"] = compat

print("BCK")
print(json.dumps(out))
print("ECK")
'''


def _clean(t: object, lim: int = 260) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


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
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"{py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=240, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BCK\n" in so and "\nECK" in so:
        sys.stdout.write(so.split("BCK\n", 1)[1].split("\nECK", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 260)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
