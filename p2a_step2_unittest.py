#!/usr/bin/env python3
"""Generic silent runner for Phase 2A Linux host test suites and source API inspection."""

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

REMOTE_TEST_PY = """import importlib.metadata as md, importlib.util, json, os, subprocess, sys
from pathlib import Path

ws = Path(sys.argv[1])
src = ws / "src"
whl = Path(sys.argv[2])

env_p = dict(os.environ)
env_p["PATH"] = f"{os.path.dirname(sys.executable)}:" + env_p.get("PATH", "")
env_p["PYTHONPATH"] = f"{src}:{src/'integrations/straggler_torch'}:{src/'tools/straggler'}:" + env_p.get("PYTHONPATH", "")

ver = md.version("tilexr-straggler") if importlib.util.find_spec("tilexr_straggler") else None
if ver != "0.2.7":
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", "--force-reinstall", str(whl)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ver = md.version("tilexr-straggler")

diag_tests = sorted(p.name for p in (src / "tests/diagnostics").iterdir()) if (src / "tests/diagnostics").is_dir() else []
int_tests = sorted(p.name for p in (src / "tests/diagnostics/integration").iterdir()) if (src / "tests/diagnostics/integration").is_dir() else []
probe_tests_mod = subprocess.run(
    [sys.executable, "-B", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import tests; print(getattr(tests, '__file__', 'NS'), list(getattr(tests, '__path__', [])))", str(src)],
    env=env_p, cwd=str(src), capture_output=True, text=True, timeout=15
).stdout.strip()

tests = [
    "tests.diagnostics.integration.test_phase2a_dynamic",
    "tests.diagnostics.integration.test_training_session",
    "tests.diagnostics.integration.test_compact_v3",
    "tests.diagnostics.integration.test_hierarchical_clock",
    "tests.diagnostics.integration.test_pangu_probe_step",
]
results = {}
runner_snip = (
    "import os, sys, types, unittest\\n"
    "src, mod = sys.argv[1], sys.argv[2]\\n"
    "sys.path.insert(0, src)\\n"
    "sys.path.insert(0, src + '/integrations/straggler_torch')\\n"
    "sys.path.insert(0, src + '/tools/straggler')\\n"
    "for k in list(sys.modules):\\n"
    "    if k == 'tests' or k.startswith('tests.'):\\n"
    "        del sys.modules[k]\\n"
    "if not os.path.isfile(src + '/tests/__init__.py'):\\n"
    "    _t = types.ModuleType('tests')\\n"
    "    _t.__path__ = [src + '/tests']\\n"
    "    sys.modules['tests'] = _t\\n"
    "if not os.path.isfile(src + '/tests/diagnostics/__init__.py'):\\n"
    "    _d = types.ModuleType('tests.diagnostics')\\n"
    "    _d.__path__ = [src + '/tests/diagnostics']\\n"
    "    sys.modules['tests.diagnostics'] = _d\\n"
    "if not os.path.isfile(src + '/tests/diagnostics/integration/__init__.py'):\\n"
    "    _i = types.ModuleType('tests.diagnostics.integration')\\n"
    "    _i.__path__ = [src + '/tests/diagnostics/integration']\\n"
    "    sys.modules['tests.diagnostics.integration'] = _i\\n"
    "suite = unittest.defaultTestLoader.loadTestsFromName(mod)\\n"
    "res = unittest.TextTestRunner(verbosity=2).run(suite)\\n"
    "raise SystemExit(0 if res.wasSuccessful() else 1)\\n"
)
for mod in tests:
    cmd = [sys.executable, "-B", "-c", runner_snip, str(src), mod]
    r = subprocess.run(cmd, cwd=str(src), env=env_p, capture_output=True, text=True, timeout=180)
    comb = ((r.stdout or "") + "\\n" + (r.stderr or "")).replace("\\r", "")
    tail_lines = [l.strip() for l in comb.splitlines() if l.strip()][-10:]
    ran = " | ".join(l.strip() for l in comb.splitlines() if l.startswith("Ran ") or l.startswith("OK") or l.startswith("FAILED"))
    results[mod.split(".")[-1]] = {
        "rc": r.returncode,
        "summary": ran[:220],
        "ok_lines": sum(1 for l in comb.splitlines() if l.rstrip().endswith(" ... ok")),
        "tail": tail_lines if r.returncode != 0 else [],
    }

dc_txt = (src / "integrations/straggler_torch/tilexr_straggler/dynamic_control.py").read_text(encoding="utf-8", errors="replace")
hpc_lines = (src / "tools/straggler/hccl_probe_compact.py").read_text(encoding="utf-8", errors="replace").splitlines()
hpc_snip = "\\n".join(f"{i+1}: {hpc_lines[i]}" for i in range(175, min(len(hpc_lines), 270)))
# Grab probe_step / training_session dynamic_control wiring hints
ps_path = src / "integrations/straggler_torch/tilexr_straggler/pangu_probe_step.py"
ps_hits = []
if ps_path.is_file():
    for i, ln in enumerate(ps_path.read_text(encoding="utf-8", errors="replace").splitlines()):
        if any(k in ln for k in ("DynamicControlPlane", "dynamic", "recalibrate", "sync_interval", "reanchor", "broadcast")):
            ps_hits.append(f"{i+1}: {ln}")

# Grab test_phase2a_dynamic.py lines mentioning calibrations / dynamic_events / age_sync
p2_lines = (src / "tests/diagnostics/integration/test_phase2a_dynamic.py").read_text(encoding="utf-8", errors="replace").splitlines()
p2_hits = [f"{i+1}: {ln}" for i, ln in enumerate(p2_lines) if any(k in ln for k in ("calibrations", "dynamic_events", "pause_ms", "0x85", "0x86", "age_ns", "reanchor", "next_sync_interval"))]

print("BT2")
print(json.dumps({
    "installed_ver": ver,
    "tests_mod": probe_tests_mod[:220],
    "diag_has_init": "__init__.py" in diag_tests,
    "int_has_init": "__init__.py" in int_tests,
    "tests": results,
    "dc_tail": dc_txt[4100:10500],
    "hpc_176_270": hpc_snip[:3200],
    "ps_hits": ps_hits[:25],
    "p2_hits": p2_hits[:25],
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