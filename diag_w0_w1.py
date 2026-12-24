#!/usr/bin/env python3
"""Generic silent-SSH diff of ops_device / cann_ops_nn between worker-0 and worker-1."""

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
        argv = [
            ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR", f"root@{args['entry_host']}", "python3 -B -",
        ]
        psrc = args["psrc"]
        ip1 = args["ip1"]
        wport = int(args.get("wport", 2222))
        code = (
            "import json, os, subprocess, sys\n"
            "from pathlib import Path\n"
            f"psrc = Path({psrc!r})\n"
            "ops_dev = (psrc / 'PanGu/ops/ops_device.py').read_text(encoding='utf-8', errors='replace')\n"
            "ops_init = (psrc / 'PanGu/ops/__init__.py').read_text(encoding='utf-8', errors='replace') if (psrc / 'PanGu/ops/__init__.py').is_file() else ''\n"
            "ad_init = (psrc / 'PanGu/adaptor/__init__.py').read_text(encoding='utf-8', errors='replace') if (psrc / 'PanGu/adaptor/__init__.py').is_file() else ''\n"
            "probe = (\n"
            "    'import json, os, sys, torch, torch_npu\\n'\n"
            "    'sys.path.insert(0, ' + repr(str(psrc)) + ')\\n'\n"
            "    'res = {\"host\": os.uname().nodename}\\n'\n"
            "    'try:\\n'\n"
            "    '  import cann_ops_nn; res[\"cann_ops_nn\"] = getattr(cann_ops_nn, \"__file__\", \"ok\")\\n'\n"
            "    'except Exception as e:\\n'\n"
            "    '  res[\"cann_ops_nn\"] = f\"ERR:{e}\"\\n'\n"
            "    'try:\\n'\n"
            "    '  import omni_training_ascendc_custom_ops; res[\"omni_ops\"] = getattr(omni_training_ascendc_custom_ops, \"__file__\", \"ok\")\\n'\n"
            "    'except Exception as e:\\n'\n"
            "    '  res[\"omni_ops\"] = f\"ERR:{e}\"\\n'\n"
            "    'res[\"has_swiglu_after\"] = hasattr(torch.ops.cann_ops_nn, \"swiglu_group\")\\n'\n"
            "    'try:\\n'\n"
            "    '  from PanGu.ops.ops_device import is_950; res[\"is_950\"] = is_950\\n'\n"
            "    'except Exception as e:\\n'\n"
            "    '  res[\"is_950\"] = f\"ERR:{e}\"\\n'\n"
            "    'try:\\n'\n"
            "    '  import PanGu.ops.fusions.fused_swiglu as f; res[\"fused_swiglu\"] = \"OK\"\\n'\n"
            "    'except Exception as e:\\n'\n"
            "    '  res[\"fused_swiglu\"] = f\"ERR:{e}\"\\n'\n"
            "    'print(\"BEGIN_OP\"); print(json.dumps(res)); print(\"END_OP\")\\n'\n"
            ")\n"
            "w0 = subprocess.run(['python3','-B','-'], input=probe, capture_output=True, text=True, timeout=30)\n"
            "w1 = subprocess.run(['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p','" + str(wport) + "','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','LogLevel=ERROR','root@" + ip1 + "','python3 -B -'], input=probe, capture_output=True, text=True, timeout=35)\n"
            "def parse(so):\n"
            "    so = (so or '').replace('\\r','')\n"
            "    return json.loads(so.split('BEGIN_OP',1)[1].split('END_OP',1)[0].strip()) if 'BEGIN_OP' in so and 'END_OP' in so else so[-300:]\n"
            # Also check site-packages cann_ops_nn versions on w0 vs w1
            "print('BEGIN_WW')\n"
            "print(json.dumps({'ops_device': ops_dev[:1200], 'ops_init': ops_init[:600], 'ad_init': ad_init[:600], 'w0': parse(w0.stdout), 'w0_rc': w0.returncode, 'w1': parse(w1.stdout), 'w1_rc': w1.returncode}, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_WW')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_WW" in so and "END_WW" in so:
            sys.stdout.write(so.split("BEGIN_WW", 1)[1].split("END_WW", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-400:], 400)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
