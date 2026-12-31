#!/usr/bin/env python3
"""Inspect exact v0.2.14 analyze-hccl --ranks stderr and full summarize-segment output on flat v0.2.13 seg1 (pure CPU)."""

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

smi = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=15).stdout
proc_lines = [l.rstrip()[:110] for l in smi.splitlines() if "No running" in l or ("|" in l and any(k in l for k in ("Process", "NA", "python", "a5_", "pretrain", "hccl"))) and "Ascend950" not in l][:12]
idle = sum(1 for l in smi.splitlines() if "No running processes found in NPU" in l)
out = {"host": os.uname().nodename.split(".")[0], "idle": idle, "proc_lines": proc_lines}

if cfg.get("run_detail"):
    try:
        if ov.exists():
            shutil.rmtree(ov)
        ov.mkdir(parents=True, exist_ok=True)
        subprocess.run([py_bin, "-m", "pip", "install", "--no-deps", "--upgrade", "--target", str(ov), str(whl)], capture_output=True, text=True, timeout=120, check=True)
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
        sd1 = sorted(sd for ident in sr.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())[1]
        rs = subprocess.run([str(cli_exe), "summarize-segment", str(sd1)], env=env, capture_output=True, text=True, timeout=60)
        rh = subprocess.run([str(cli_exe), "analyze-hccl", str(sd1), "--ranks", "0", "1", "2", "3", "4", "5", "6", "7", "--minimum-ns", "1000000", "--marker-noise-ns", "10000"], env=env, capture_output=True, text=True, timeout=120)
        # Also test putting --ranks before positional segment_dir (subparser quirk check)
        rh2 = subprocess.run([str(cli_exe), "analyze-hccl", "--minimum-ns", "1000000", "--marker-noise-ns", "10000", "--ranks", "0", "1", "2", "3", "4", "5", "6", "7", str(sd1)], env=env, capture_output=True, text=True, timeout=120)
        # Also test without --ranks
        rh3 = subprocess.run([str(cli_exe), "analyze-hccl", "--minimum-ns", "1000000", "--marker-noise-ns", "10000", str(sd1)], env=env, capture_output=True, text=True, timeout=120)
        # Also test with -- option terminator before positional
        rh4 = subprocess.run([str(cli_exe), "analyze-hccl", "--minimum-ns", "1000000", "--marker-noise-ns", "10000", "--ranks", "0", "1", "2", "3", "4", "5", "6", "7", "--", str(sd1)], env=env, capture_output=True, text=True, timeout=120)
        sj = json.loads(rs.stdout) if rs.returncode == 0 else None
        out["summ_keys"] = sorted(sj.keys()) if isinstance(sj, dict) else None
        out["summ_compact"] = {k: sj.get(k) for k in ("schema", "layout", "bucket_count", "host_count", "node_summary_count", "link_summary_count", "link_status", "link_health", "suspect_ranks", "recommended_commands", "elapsed_ns")} if isinstance(sj, dict) else {"rc": rs.returncode, "err": rs.stderr[-200:]}
        out["rh_after"] = {"rc": rh.returncode, "err": (rh.stderr or "")[-220:]}
        out["rh_before_no_sep"] = {"rc": rh2.returncode, "err": (rh2.stderr or "")[-220:]}
        out["rh_no_ranks"] = {"rc": rh3.returncode, "status": (json.loads(rh3.stdout).get("status") if rh3.returncode == 0 else None), "err": (rh3.stderr or "")[-180:]}
        out["rh_with_sep"] = {"rc": rh4.returncode, "status": (json.loads(rh4.stdout).get("status") if rh4.returncode == 0 else None), "selected": (json.loads(rh4.stdout).get("selected_ranks") if rh4.returncode == 0 else None), "err": (rh4.stderr or "")[-180:]}
    finally:
        shutil.rmtree(ov, ignore_errors=True)

print("BDT")
print(json.dumps(out))
print("EDT")
'''


def _clean(t: object, lim: int = 240) -> str:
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
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"{args['python_bin']} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=240, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BDT\n" in so and "\nEDT" in so:
        sys.stdout.write(so.split("BDT\n", 1)[1].split("\nEDT", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 240)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
