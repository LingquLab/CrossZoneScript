#!/usr/bin/env python3
"""Inspect test_probe_segments Gloo traceback, run CLI tests directly per CMakeLists.txt, and check remaining Step 2 details."""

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

REMOTE_PY = """import base64, json, os, subprocess, sys
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
ws = Path(cfg["ws"])
src = ws / "src"
ov = ws / "py_overlay"
bin_dir = ov / "bin"
ov_lib = ov / "tilexr_straggler" / "lib"

env_p = dict(os.environ)
env_p["PATH"] = f"{bin_dir}:{os.path.dirname(sys.executable)}:" + env_p.get("PATH", "")
env_p["PYTHONPATH"] = f"{ov}:{src}:{src/'tools/straggler'}:" + env_p.get("PYTHONPATH", "")
env_p["LD_LIBRARY_PATH"] = f"{ov_lib}:" + env_p.get("LD_LIBRARY_PATH", "")
env_p["PYTHONUNBUFFERED"] = "1"

# 1. Read tests/diagnostics/CMakeLists.txt lines for the 3 CLI scripts + probe_segments
cm_txt = (src / "tests/diagnostics/CMakeLists.txt").read_text(encoding="utf-8", errors="replace")
idx = cm_txt.find("pangu_probe_step_gate")
cm_tail = cm_txt[max(0, idx - 80):idx + 3500]

# 2. Run test_probe_segments.py directly (with full stderr/stdout capture of the error!)
runner_seg = (
    "import importlib, os, sys, traceback, types, unittest\\n"
    "src, ov = sys.argv[1], sys.argv[2]\\n"
    "for p in (src + '/tests/diagnostics/integration', src + '/tests/diagnostics', src + '/tools/straggler', src, ov):\\n"
    "    if p not in sys.path: sys.path.insert(0, p)\\n"
    "for k in list(sys.modules):\\n"
    "    if k == 'tests' or k.startswith('tests.'): del sys.modules[k]\\n"
    "_t = types.ModuleType('tests'); _t.__path__ = [src + '/tests']; sys.modules['tests'] = _t\\n"
    "_d = types.ModuleType('tests.diagnostics'); _d.__path__ = [src + '/tests/diagnostics']; sys.modules['tests.diagnostics'] = _d; _t.diagnostics = _d\\n"
    "_s = types.ModuleType('tests.diagnostics.integration'); _s.__path__ = [src + '/tests/diagnostics/integration']; sys.modules['tests.diagnostics.integration'] = _s; _d.integration = _s\\n"
    "m = importlib.import_module('tests.diagnostics.integration.test_probe_segments')\\n"
    "suite = unittest.defaultTestLoader.loadTestsFromModule(m)\\n"
    "res = unittest.TextTestRunner(verbosity=2).run(suite)\\n"
    "raise SystemExit(0 if res.wasSuccessful() else 1)\\n"
)
r_seg = subprocess.run([sys.executable, "-B", "-c", runner_seg, str(src), str(ov)], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=180)
seg_comb = ((r_seg.stdout or "") + "\\n" + (r_seg.stderr or "")).replace("\\r", "")

# 3. Also run test_probe_segments.py directly as script (with tilexr_straggler overlay)
r_seg_direct = subprocess.run(
    [sys.executable, "-B", str(src / "tests/diagnostics/integration/test_probe_segments.py")],
    cwd=str(src), env=env_p, capture_output=True, text=True, timeout=180,
)
seg_direct_comb = ((r_seg_direct.stdout or "") + "\\n" + (r_seg_direct.stderr or "")).replace("\\r", "")

# 4. Run the 3 CLI scripts directly (with tool path arg as CMakeLists likely does)
cli_res = {}
tool_bin = src / "tools/straggler/tilexr-straggler"
ov_cli = bin_dir / "tilexr-straggler"
for name in ("test_hccl_probe_analysis.py", "test_perfetto_export.py", "test_timestamp_analysis.py"):
    sp = src / "tests/diagnostics/integration" / name
    # Try exact args pattern: first try with tool_bin, if rc!=0 show usage
    r_c = subprocess.run([sys.executable, "-B", str(sp), str(tool_bin)], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=120)
    if r_c.returncode != 0:
        r_c2 = subprocess.run([sys.executable, "-B", str(sp)], cwd=str(src), env=env_p, capture_output=True, text=True, timeout=120)
        rc_use = r_c2 if r_c2.returncode == 0 else r_c
        used_arg = "none" if r_c2.returncode == 0 else "tool_bin"
    else:
        rc_use = r_c
        used_arg = "tool_bin"
    co = ((rc_use.stdout or "") + "\\n" + (rc_use.stderr or "")).replace("\\r", "").strip()
    cli_res[name] = {"rc": rc_use.returncode, "used_arg": used_arg, "out": co[-600:]}

# 5. Also check test_compact_v3.cpp flags/prefix coverage & test_training_session env fail-closed lines
# (just verify via grep on source!)
cv3_txt = (src / "tests/diagnostics/integration/test_compact_v3.py").read_text(encoding="utf-8", errors="replace")
ts_txt = (src / "tests/diagnostics/integration/test_training_session.py").read_text(encoding="utf-8", errors="replace")
# Also check global site-packages version vs overlay
gp_ver = subprocess.run([sys.executable, "-B", "-c", "import importlib.metadata as m; print(m.version('tilexr-straggler'))"], capture_output=True, text=True).stdout.strip()

print("BR2")
print(json.dumps({
    "global_ver": gp_ver,
    "cm_tail": cm_tail[:2200],
    "seg_runner_rc": r_seg.returncode,
    "seg_runner_tb": seg_comb[-3500:],
    "seg_direct_rc": r_seg_direct.returncode,
    "seg_direct_out": seg_direct_comb[-1800:],
    "cli_res": cli_res,
    "cv3_has_cpp14": "c++14" in cv3_txt,
    "cv3_prefixes": [l.strip()[:100] for l in cv3_txt.splitlines() if "prefix" in l.lower() or "keep_first" in l.lower() or "stride" in l.lower()][:10],
    "ts_has_probe_every": "TILEXR_HCCL_PROBE_EVERY" in ts_txt,
}))
print("ER2")
"""


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        opts = [
            "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["peer_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=12",
            "-o", "LogLevel=ERROR",
        ]
        cfg_b64 = base64.b64encode(json.dumps({"ws": args["peer_base"]}).encode("utf-8")).decode("ascii")
        py_cmd = args.get("peer_python", "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11")
        cmd = [ssh_bin, *opts, f"{args['peer_user']}@{args['entry_host']}", f"source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; {py_cmd} -B - {cfg_b64}"]
        r = subprocess.run(cmd, input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=300, creationflags=NO_WIN)
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BR2\n" not in so or "ER2" not in so:
            sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
            return 0
        sys.stdout.write(so.split("BR2\n", 1)[1].split("ER2", 1)[0].strip() + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
