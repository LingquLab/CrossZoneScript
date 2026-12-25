#!/usr/bin/env python3
"""Confirm verbose test_distributed_segments_gloo PASS line, check node PanGu readiness and job idle count."""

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

NB_CHK = (
    "import json, os, subprocess\n"
    "from pathlib import Path\n"
    "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
    "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
    "caps=[l for l in Path('/proc/self/status').read_text().splitlines() if l.startswith('CapEff:')]\n"
    "sfs=os.path.isdir('/mnt/sfsturbo/tilexr')\n"
    "hrn=os.path.isfile('/usr/host-lib64/libhrn5.so')\n"
    "tn=''\n"
    "for py in ('/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11','python3'):\n"
    "  if os.path.isfile(py) or py=='python3':\n"
    "    r=subprocess.run([py,'-B','-c','import torch,torch_npu;print(torch.__version__,torch_npu.__version__)'],capture_output=True,text=True,timeout=15)\n"
    "    if r.returncode==0: tn=r.stdout.strip().splitlines()[-1]; break\n"
    "print('NBJ'+json.dumps({'idle':idle,'caps':caps,'sfsturbo':sfs,'libhrn5':hrn,'torch_npu':tn}))\n"
)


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
        host = args["entry_host"]
        opts = [
            "-F", "none", "-T", "-i", args["key_path"],
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
            "-o", "LogLevel=ERROR",
        ]
        # 1. Verbose test_probe_segments.py run on build peer
        ws = args["peer_base"]
        py_cmd = args["peer_python"]
        v_cmd = (
            f"source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || true; "
            f"export PATH={ws}/py_overlay/bin:$PATH; "
            f"export PYTHONPATH={ws}/py_overlay:{ws}/src:{ws}/src/tools/straggler:$PYTHONPATH; "
            f"export LD_LIBRARY_PATH={ws}/py_overlay/tilexr_straggler/lib:$LD_LIBRARY_PATH; "
            f"cd {ws}/src && {py_cmd} -B tests/diagnostics/integration/test_probe_segments.py -v"
        )
        rp = subprocess.run(
            [ssh_bin, *opts, "-p", str(int(args["peer_port"])), f"{args['peer_user']}@{host}", v_cmd],
            capture_output=True, text=True, timeout=120, creationflags=NO_WIN,
        )
        comb = ((rp.stdout or "") + "\n" + (rp.stderr or "")).replace("\r", "")
        v_lines = [l.strip() for l in comb.splitlines() if " ... " in l or l.startswith("Ran ") or l.strip() in ("OK", "FAILED")]

        # 2. Quick read-only readiness check on notebooks & job port
        env_chk = {}
        for item in args.get("nodes", []):
            name, port, user = item["name"], int(item["port"]), item["user"]
            try:
                with socket.create_connection((host, port), timeout=3.0):
                    pass
                r = subprocess.run(
                    [ssh_bin, *opts, "-p", str(port), f"{user}@{host}", "python3 -B -"],
                    input=NB_CHK, capture_output=True, text=True, timeout=30, creationflags=NO_WIN,
                )
                so = (r.stdout or "").replace("\r", "")
                if "NBJ{" in so:
                    env_chk[name] = json.loads(so.split("NBJ", 1)[1].splitlines()[0].strip())
                else:
                    env_chk[name] = {"rc": r.returncode, "err": _clean(r.stderr, 120)}
            except Exception as exc:
                env_chk[name] = {"reachable": False, "err": type(exc).__name__}

        # 3. Also inspect exact v0.2.8 prefix_stride_v1 formula in segments.py (tiny snip)
        r_f = subprocess.run(
            [ssh_bin, *opts, "-p", str(int(args["peer_port"])), f"{args['peer_user']}@{host}",
             f"grep -n -C 5 'prefix_stride_v1' {ws}/src/integrations/straggler_torch/tilexr_straggler/segments.py | head -n 20"],
            capture_output=True, text=True, timeout=20, creationflags=NO_WIN,
        )
        ps_snip = _clean(r_f.stdout, 500)

        sys.stdout.write(json.dumps({
            "seg_verbose_rc": rp.returncode,
            "seg_verbose_lines": v_lines[:15],
            "env_chk": env_chk,
            "prefix_stride_snip": ps_snip,
        }, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 240)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
