#!/usr/bin/env python3
"""Generic silent-SSH diagnostic for peer node1 error, custom op env diff, and cleanup of own hung run."""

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
            "-o", "LogLevel=ERROR",
            f"{args.get('entry_user', 'root')}@{args['entry_host']}",
            "python3 -B -",
        ]
        log1 = args["log1"]
        ips = args["ips"]
        wport = int(args.get("wport", 2222))
        clean_tag = args.get("clean_tag", "")
        code = (
            "import json, os, signal, subprocess, time\n"
            "from pathlib import Path\n"
            f"p = Path({log1!r})\n"
            "lines = p.read_text(encoding='utf-8', errors='replace').splitlines() if p.is_file() else []\n"
            "tb_i = next((i for i, l in enumerate(lines) if 'Traceback' in l), 0)\n"
            "tb = '\\n'.join(lines[tb_i:tb_i+60])[:3500]\n"
            "errs = [l[:220] for l in lines if any(k in l for k in ('Error','Exception','AssertionError','ValueError','AttributeError','ImportError'))][:20]\n"
            # Check worker-0 env vs worker-1 torch.ops.cann_ops_nn + check/clean only own hung pretrain_omni/torchrun
            "check_py = 'import json, os, torch, torch_npu; print(json.dumps({\"has_swiglu\": hasattr(torch.ops.cann_ops_nn, \"swiglu_group\"), \"ops_dir\": [x for x in dir(torch.ops.cann_ops_nn) if \"swi\" in x.lower()][:10], \"ld_len\": len(os.getenv(\"LD_LIBRARY_PATH\",\"\"))}))'\n"
            "w0_op = subprocess.run(['python3','-B','-c',check_py], capture_output=True, text=True, timeout=20)\n"
            "w1_op = subprocess.run(['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p',str(" + str(wport) + "),'-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','LogLevel=ERROR','root@" + ips[1] + "','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1; python3 -B -c ' + repr(check_py)], capture_output=True, text=True, timeout=25)\n"
            # Compare all os.environ keys on w0 matching ASCEND/ATB/OP/TORCH/NPU/OMNI/CANN/PYTHON
            "w0_env = {k: v[:180] for k, v in os.environ.items() if any(t in k for t in ('ASCEND','ATB','CANN','OP_','OMNI','HCCL','PYTHON','CUSTOM'))}\n"
            # Check and cleanly terminate only our own hung run matching clean_tag or pretrain_omni on w0..w3
            "cleaned = {}\n"
            f"clean_tag = {clean_tag!r}\n"
            "for idx, ip in enumerate(" + repr(ips) + "):\n"
            "    clean_script = (\n"
            "        'import json, os, signal, time\\n'\n"
            "        'killed=[]\\n'\n"
            "        'me=os.getpid()\\n'\n"
            "        'for pid in os.listdir(\"/proc\"):\\n'\n"
            "        '  if not pid.isdigit() or int(pid)==me: continue\\n'\n"
            "        '  try: c=open(f\"/proc/{pid}/cmdline\",\"rb\").read().replace(bytes([0]),b\" \").decode(\"utf-8\",\"replace\")\\n'\n"
            "        '  except OSError: continue\\n'\n"
            "        '  if \"pretrain_omni\" in c or (\"torchrun\" in c and ' + repr(clean_tag) + ' in c):\\n'\n"
            "        '    try: os.kill(int(pid), signal.SIGTERM); killed.append(int(pid))\\n'\n"
            "        '    except OSError: pass\\n'\n"
            "        'if killed: time.sleep(1.5)\\n'\n"
            "        'print(\"BEGIN_K\"); print(json.dumps(killed)); print(\"END_K\")\\n'\n"
            "    )\n"
            "    av = ['python3','-B','-'] if idx==0 else ['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p','" + str(wport) + "','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','LogLevel=ERROR',f'root@{ip}','python3 -B -']\n"
            "    pr = subprocess.run(av, input=clean_script, capture_output=True, text=True, timeout=20)\n"
            "    so = (pr.stdout or '').replace('\\r','')\n"
            "    cleaned[str(idx)] = json.loads(so.split('BEGIN_K',1)[1].split('END_K',1)[0].strip()) if 'BEGIN_K' in so and 'END_K' in so else so[-120:]\n"
            "print('BEGIN_D_JSON')\n"
            "print(json.dumps({'tb': tb, 'errs': errs, 'w0_op': (w0_op.stdout+w0_op.stderr)[-300:], 'w1_op': (w1_op.stdout+w1_op.stderr)[-300:], 'w0_env_keys': sorted(w0_env.keys()), 'w0_custom': {k:v for k,v in w0_env.items() if 'CUSTOM' in k or 'ATB' in k or 'OPP' in k or 'VENDOR' in k}, 'cleaned': cleaned}, ensure_ascii=True, separators=(',', ':')))\n"
            "print('END_D_JSON')\n"
        )
        p = subprocess.run(argv, input=code.encode("utf-8"), capture_output=True, timeout=60, creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_D_JSON" in so and "END_D_JSON" in so:
            sys.stdout.write(so.split("BEGIN_D_JSON", 1)[1].split("END_D_JSON", 1)[0].strip() + "\n")
            return 0
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(p.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-400:], 400)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
