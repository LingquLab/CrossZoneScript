#!/usr/bin/env python3
"""Generic Step 2 runner: isolated 0.2.8 wheel install, all 10 Linux host/Gloo tests, and read-only cluster re-check."""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_TEST_PY = """import base64, glob, importlib.metadata as md, json, os, shutil, subprocess, sys
from pathlib import Path

cfg = json.loads(base64.b64decode(sys.argv[1]).decode("utf-8"))
ws = Path(cfg["ws"])
src = ws / "src"
whls = sorted((ws / "dist").glob("tilexr_straggler-0.2.8-*.whl"))
if not whls:
    print("BT2"); print(json.dumps({"aborted": "wheel_missing"})); print("ET2"); sys.exit(0)
whl = whls[0]

# Isolated --target overlay so we never mutate shared site-packages
ov = ws / "py_overlay"
if ov.exists():
    shutil.rmtree(ov)
ov.mkdir(parents=True, exist_ok=True)
pip_r = subprocess.run(
    [sys.executable, "-m", "pip", "install", "--no-deps", "--upgrade", "--target", str(ov), str(whl)],
    capture_output=True, text=True, timeout=60,
)
if pip_r.returncode != 0:
    print("BT2"); print(json.dumps({"aborted": "pip_target_failed", "err": (pip_r.stderr or "")[-400:]})); print("ET2"); sys.exit(0)

# Ensure bin wrapper for tilexr-straggler exists in overlay
bin_dir = ov / "bin"
bin_dir.mkdir(exist_ok=True)
cli_exe = bin_dir / "tilexr-straggler"
cli_exe.write_text(f"#!{sys.executable}\\nimport sys\\nfrom tilexr_straggler.cli import main\\nraise SystemExit(main())\\n", encoding="utf-8")
cli_exe.chmod(0o755)

env_p = dict(os.environ)
env_p["PATH"] = f"{bin_dir}:{os.path.dirname(sys.executable)}:" + env_p.get("PATH", "")
env_p["PYTHONPATH"] = f"{ov}:{src}:{src/'tools/straggler'}:" + env_p.get("PYTHONPATH", "")
# Build LD_LIBRARY_PATH with overlay libs (no low-level RDMA/clock vars!)
ov_lib = ov / "tilexr_straggler" / "lib"
env_p["LD_LIBRARY_PATH"] = f"{ov_lib}:" + env_p.get("LD_LIBRARY_PATH", "")
env_p["PYTHONUNBUFFERED"] = "1"
# Check installed version + torch + g++
chk_r = subprocess.run(
    [sys.executable, "-B", "-c",
     "import importlib.metadata as md, tilexr_straggler, json, torch, torch.distributed as d; "
     "print('CV'+json.dumps({'ver': md.version('tilexr-straggler'), 'file': tilexr_straggler.__file__, 'torch': torch.__version__, 'gloo': d.is_gloo_available()}))"],
    env=env_p, capture_output=True, text=True, timeout=30,
)
chk_line = next((l[2:] for l in (chk_r.stdout or "").splitlines() if l.startswith("CV{")), "{}")
chk = json.loads(chk_line)

tests = [
    ("tests.diagnostics.integration.test_compact_v3", "integration"),
    ("tests.diagnostics.integration.test_training_session", "integration"),
    ("tests.diagnostics.integration.test_probe_segments", "integration"),
    ("tests.diagnostics.integration.test_phase2a_dynamic", "integration"),
    ("tests.diagnostics.integration.test_hierarchical_clock", "integration"),
    ("tests.diagnostics.integration.test_pangu_probe_step", "integration"),
    ("tests.diagnostics.integration.test_hccl_probe_analysis", "integration"),
    ("tests.diagnostics.integration.test_perfetto_export", "integration"),
    ("tests.diagnostics.integration.test_timestamp_analysis", "integration"),
    ("tests.diagnostics.unit.test_clock_residual", "unit"),
]

runner_snip = (
    "import importlib, os, sys, traceback, types, unittest\\n"
    "src, mod, sub, ov = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]\\n"
    "for p in (src + '/tests/diagnostics/' + sub, src + '/tests/diagnostics', src + '/tools/straggler', src, ov):\\n"
    "    if p not in sys.path: sys.path.insert(0, p)\\n"
    "for k in list(sys.modules):\\n"
    "    if k == 'tests' or k.startswith('tests.'): del sys.modules[k]\\n"
    "_t = types.ModuleType('tests'); _t.__path__ = [src + '/tests']; sys.modules['tests'] = _t\\n"
    "_d = types.ModuleType('tests.diagnostics'); _d.__path__ = [src + '/tests/diagnostics']; sys.modules['tests.diagnostics'] = _d; _t.diagnostics = _d\\n"
    "_s = types.ModuleType('tests.diagnostics.' + sub); _s.__path__ = [src + '/tests/diagnostics/' + sub]; sys.modules['tests.diagnostics.' + sub] = _s; setattr(_d, sub, _s)\\n"
    "try:\\n"
    "    m = importlib.import_module(mod)\\n"
    "except Exception:\\n"
    "    traceback.print_exc(); raise SystemExit(2)\\n"
    "suite = unittest.defaultTestLoader.loadTestsFromModule(m)\\n"
    "res = unittest.TextTestRunner(verbosity=2).run(suite)\\n"
    "raise SystemExit(0 if res.wasSuccessful() else 1)\\n"
)

results = {}
for mod, sub in tests:
    tname = mod.split(".")[-1]
    # Keep per-test tmp inside ws/tmp
    r = subprocess.run(
        [sys.executable, "-B", "-c", runner_snip, str(src), mod, sub, str(ov)],
        cwd=str(src), env=env_p, capture_output=True, text=True, timeout=240,
    )
    comb = ((r.stdout or "") + "\\n" + (r.stderr or "")).replace("\\r", "")
    ran = " | ".join(l.strip() for l in comb.splitlines() if l.startswith("Ran ") or l.startswith("OK") or l.startswith("FAILED"))
    ok_n = sum(1 for l in comb.splitlines() if l.rstrip().endswith(" ... ok"))
    skips = [l.strip()[:140] for l in comb.splitlines() if " ... skipped " in l]
    gloo_lines = [l.strip()[:140] for l in comb.splitlines() if "gloo" in l.lower() and (" ... ok" in l or " ... skipped" in l or " ... FAIL" in l or " ... ERROR" in l)]
    results[tname] = {
        "rc": r.returncode,
        "summary": ran[:220],
        "ok": ok_n,
        "skipped": skips[:6],
        "gloo": gloo_lines[:6],
        "tail": [l.strip()[:160] for l in comb.splitlines() if l.strip()][-12:] if r.returncode != 0 else [],
    }

# Also extract key add_test lines from tests/diagnostics/CMakeLists.txt if present
cm_tests = []
cm_p = src / "tests/diagnostics/CMakeLists.txt"
if cm_p.is_file():
    cm_tests = [l.strip()[:120] for l in cm_p.read_text(encoding="utf-8", errors="replace").splitlines() if "add_test" in l or "NAME " in l][:30]

# Also check v0.2.8 CLI defaults & segments.py presence
cli_v = subprocess.run([str(cli_exe), "--help"], env=env_p, capture_output=True, text=True, timeout=15)

print("BT2")
print(json.dumps({
    "chk": chk,
    "py_exe": sys.executable,
    "results": results,
    "cm_tests_head": cm_tests[:16],
    "cli_rc": cli_v.returncode,
}))
print("ET2")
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
        key_path = args["key_path"]
        entry_host = args["entry_host"]
        opts = [
            "-F", "none", "-T", "-i", key_path,
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=12",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=15",
            "-o", "LogLevel=ERROR",
        ]
        p_ssh = [ssh_bin, *opts, "-p", str(int(args["peer_port"])), f"{args['peer_user']}@{entry_host}"]
        cfg_b64 = base64.b64encode(json.dumps({"ws": args["peer_base"]}).encode("utf-8")).decode("ascii")
        py_cmd = args.get("peer_python", "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11")
        r = subprocess.run(p_ssh + [f"source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; {py_cmd} -B - {cfg_b64}"], input=REMOTE_TEST_PY.encode("utf-8"), capture_output=True, timeout=660, creationflags=NO_WIN)
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BT2\n" not in so or "ET2" not in so:
            sys.stdout.write(json.dumps({"aborted": "test_parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 400), "tail": _clean(so[-400:], 400)}) + "\n")
            return 0
        out = json.loads(so.split("BT2\n", 1)[1].split("ET2", 1)[0].strip())

        # Optional read-only check of candidate job busy process cmdline (no kill!)
        chk_port = args.get("recheck_job_port")
        if chk_port:
            try:
                with socket.create_connection((entry_host, int(chk_port)), timeout=3.0):
                    jr = subprocess.run(
                        [ssh_bin, *opts, "-p", str(int(chk_port)), f"root@{entry_host}",
                         "python3 -B -c \"import json,subprocess; s=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout; idle=sum(1 for l in s.splitlines() if 'No running processes found in NPU' in l); ps=subprocess.run(['ps','-eo','pid,user,etime,cmd','--no-headers'],capture_output=True,text=True,timeout=10).stdout; hits=[l.strip()[:140] for l in ps.splitlines() if 'python' in l and 'npu' not in l.lower() and 'jupyter' not in l.lower() and 'lsp' not in l.lower()][:6]; print('BJ'+json.dumps({'idle':idle,'ps':hits}))\""],
                        capture_output=True, text=True, timeout=20, creationflags=NO_WIN,
                    )
                    jso = (jr.stdout or "").replace("\r", "")
                    if "BJ{" in jso:
                        out["job_recheck"] = json.loads(jso.split("BJ", 1)[1].splitlines()[0].strip())
            except Exception as exc:
                out["job_recheck"] = {"reachable": False, "err": type(exc).__name__}

        sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
