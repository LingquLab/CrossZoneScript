#!/usr/bin/env python3
"""Generic silent runner for Phase 2A Linux host test suites and dynamic_control API inspection."""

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

REMOTE_TEST_PY = """import json, os, subprocess, sys
from pathlib import Path

ws = Path(sys.argv[1])
src = ws / "src"
whl = Path(sys.argv[2])

# Install 0.2.7 wheel (check no running tilexr/pretrain procs on this node first)
env_p = dict(os.environ)
env_p["PATH"] = f"{os.path.dirname(sys.executable)}:" + env_p.get("PATH", "")
env_p["PYTHONPATH"] = f"{src}:{src/'integrations/straggler_torch'}:{src/'tools/straggler'}:" + env_p.get("PYTHONPATH", "")
# Install wheel cleanly
subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", "--force-reinstall", str(whl)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
import importlib.metadata as md
ver = md.version("tilexr-straggler")
try:
    gxx = subprocess.run(["g++", "--version"], capture_output=True, text=True, env=env_p).stdout.splitlines()
    gxx_ver = gxx[0] if gxx else "missing"
except Exception as exc:
    gxx_ver = f"err:{type(exc).__name__}"

tests = [
    "tests/diagnostics/integration/test_phase2a_dynamic.py",
    "tests/diagnostics/integration/test_training_session.py",
    "tests/diagnostics/integration/test_compact_v3.py",
    "tests/diagnostics/integration/test_hierarchical_clock.py",
    "tests/diagnostics/integration/test_pangu_probe_step.py",
]
results = {}
for rel in tests:
    tp = src / rel
    cmd = [sys.executable, "-B", "-m", "unittest", "-v", str(tp)]
    r = subprocess.run(cmd, cwd=str(src), env=env_p, capture_output=True, text=True, timeout=180)
    comb = ((r.stdout or "") + "\\n" + (r.stderr or "")).replace("\\r", "")
    # Extract summary line (Ran N tests ... OK/FAILED)
    tail_lines = [l.strip() for l in comb.splitlines() if l.strip()][-8:]
    ran = ""
    for l in comb.splitlines():
        if l.startswith("Ran ") or l.startswith("OK") or l.startswith("FAILED"):
            ran += l.strip() + " | "
    results[Path(rel).name] = {"rc": r.returncode, "summary": ran.strip(" | ")[:200], "tail": tail_lines[-5:] if r.returncode != 0 else []}

dc_txt = (src / "integrations/straggler_torch/tilexr_straggler/dynamic_control.py").read_text(encoding="utf-8", errors="replace") if (src / "integrations/straggler_torch/tilexr_straggler/dynamic_control.py").is_file() else ""
# Also grab compact frame 0x85/0x86 reader info from hccl_probe_compact.py
hpc_txt = (src / "tools/straggler/hccl_probe_compact.py").read_text(encoding="utf-8", errors="replace") if (src / "tools/straggler/hccl_probe_compact.py").is_file() else ""
hpc_hits = [f"{i+1}: {l}" for i, l in enumerate(hpc_txt.splitlines()) if any(k in l for k in ("0x85", "0x86", "age_sync", "generation", "calibrat", "clock_gen"))]
# Also grab test_phase2a_dynamic.py test method names
p2t = (src / "tests/diagnostics/integration/test_phase2a_dynamic.py").read_text(encoding="utf-8", errors="replace")
p2t_defs = [l.strip() for l in p2t.splitlines() if l.strip().startswith("def test_")]

print("BT2")
print(json.dumps({
    "python": sys.executable,
    "py_ver": sys.version.split()[0],
    "gxx": gxx_ver,
    "installed_ver": ver,
    "tests": results,
    "p2t_defs": p2t_defs,
    "dc_head": dc_txt[:4200],
    "hpc_hits": hpc_hits[:25],
}))
print("ET2")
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
            "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR", f"root@{args['entry_host']}",
        ]
        r = subprocess.run(
            [ssh_bin] + opts + [f"PY=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11; [ -x \"$PY\" ] || PY=python3; \"$PY\" -B - {shlex.quote(args['remote_ws'])} {shlex.quote(args['wheel_path'])}"],
            input=REMOTE_TEST_PY.encode("utf-8"), capture_output=True, timeout=360, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BT2\n" in so and "ET2" in so:
            sys.stdout.write(so.split("BT2\n", 1)[1].split("ET2", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 400), "tail": _clean(so[-400:], 400)}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
