#!/usr/bin/env python3
"""Read-only inspection of tilexr_straggler segments.py, training.py hooks, and worker idle state."""

from __future__ import annotations

import argparse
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

REMOTE = r'''#!/usr/bin/env python3
import concurrent.futures
import json
import os
import subprocess
import sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
import tilexr_straggler
import tilexr_straggler.segments as sg
import tilexr_straggler.training as tr

sg_txt = Path(sg.__file__).read_text(encoding="utf-8", errors="replace")
tr_lines = Path(tr.__file__).read_text(encoding="utf-8", errors="replace").splitlines()
tr_seg_hits = [f"{i+1}:{l}" for i, l in enumerate(tr_lines) if any(k in l for k in ("Segments", "segments", "rotate", "close(", "begin_step", "exchange", "snapshot"))]

# Check idle on worker indices
idxs = cfg.get("worker_indices", [0, 1, 2, 3])
vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]

def _ssh_argv(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]

code = (
    "import json, os, subprocess\n"
    "smi = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
    "idle = sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
    "me = os.getpid(); left = []\n"
    "for pid in os.listdir('/proc'):\n"
    "  if not pid.isdigit() or int(pid) == me: continue\n"
    "  try: c = open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
    "  except OSError: continue\n"
    "  if any(k in c for k in ('pretrain_omni','torchrun','launch_omni_')): left.append(int(pid))\n"
    "print('BC'); print(json.dumps({'host': os.uname().nodename.split('.')[0], 'idle': idle, 'leftover': left})); print('EC')\n"
)

def one(i):
    av = ["python3", "-B", "-"] if i == 0 else _ssh_argv(vc[i], "python3 -B -")
    r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=20)
    so = (r.stdout or "").replace("\r", "")
    if "BC\n" in so and "EC" in so:
        return str(i), {"ok": True, **json.loads(so.split("BC\n", 1)[1].split("EC", 1)[0].strip())}
    return str(i), {"ok": False, "rc": r.returncode}

with concurrent.futures.ThreadPoolExecutor(max_workers=len(idxs)) as ex:
    idle_map = dict(ex.map(one, idxs))

ws_root = Path(cfg["ws_root"])
cfg_cand = ws_root / "runs/pangu32p-big24l-r2/cfg.json"
found_cfgs = sorted(str(p) for p in (ws_root / "runs").glob("*/cfg.json")) if (ws_root / "runs").is_dir() else []

out = {
    "ver": getattr(tilexr_straggler, "__version__", None),
    "idle": idle_map,
    "cfg_exists": cfg_cand.is_file(),
    "found_cfgs": found_cfgs[-10:],
    "sg_file": sg.__file__,
    "sg_len": len(sg_txt),
    "sg_src": sg_txt,
    "tr_seg_hits": tr_seg_hits,
}
print("BINS")
print(json.dumps(out))
print("EINS")
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        opts = [
            "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR",
        ]
        py_bin = args["python_bin"]
        import shlex
        r = subprocess.run(
            [ssh_bin, *opts, f"root@{args['entry_host']}", f"{py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
            input=REMOTE.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BINS\n" in so and "EINS" in so:
            payload = so.split("BINS\n", 1)[1].split("EINS", 1)[0].strip()
            sys.stdout.write(payload + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": CTRL_RE.sub("?", r.stderr.decode("utf-8", "replace")[:240])}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"err": str(exc)[:200]}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
