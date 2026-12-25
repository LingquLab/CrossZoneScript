#!/usr/bin/env python3
"""Generic 16-worker / 128P preparation: verify Python/NPU stack, assets, and install target wheel."""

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

REMOTE_PREP = r'''import concurrent.futures, hashlib, json, os, re, subprocess, sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
whl_p = Path(cfg["wheel_path"])
exp_sha = cfg["expected_sha256"]
exp_ver = cfg["expected_ver"]

# 1. Verify staged assets on shared SFS Turbo
assets = {}
if whl_p.is_file():
    h = hashlib.sha256(whl_p.read_bytes()).hexdigest()
    assets["wheel"] = {"exists": True, "size": whl_p.stat().st_size, "sha_ok": h == exp_sha, "sha256": h}
else:
    assets["wheel"] = {"exists": False}
for k, pstr in cfg.get("check_paths", {}).items():
    p = Path(pstr)
    assets[k] = {"exists": p.exists(), "size": p.stat().st_size if p.is_file() else None}

ref_args = []
if cfg.get("ref_cfg_path") and Path(cfg["ref_cfg_path"]).is_file():
    rcfg = json.loads(Path(cfg["ref_cfg_path"]).read_text(encoding="utf-8"))
    ref_args = rcfg.get("pangu_args", [])

# 2. Check exact active python / torch_npu / cann_ops_nn on worker-0
py_bin = cfg.get("python_bin") or sys.executable
stk_code = (
    "import json, sys\n"
    "res = {'py': sys.executable, 'ver': sys.version.split()[0]}\n"
    "for mod in ('torch', 'torch_npu', 'cann_ops_nn', 'numpy', 'transformers'):\n"
    "  try:\n"
    "    m = __import__(mod)\n"
    "    res[mod] = getattr(m, '__version__', 'ok')\n"
    "  except Exception as e:\n"
    "    res[mod] = f'ERR:{type(e).__name__}:{str(e)[:80]}'\n"
    "try:\n"
    "  import torch, torch_npu, cann_ops_nn\n"
    "  res['swiglu_group'] = hasattr(torch.ops.cann_ops_nn, 'swiglu_group')\n"
    "except Exception as e:\n"
    "  res['swiglu_group'] = f'ERR:{e}'\n"
    "print('BST'); print(json.dumps(res)); print('EST')\n"
)
env_s = dict(os.environ)
env_s["PATH"] = f"{os.path.dirname(py_bin)}:" + env_s.get("PATH", "")
p_stk = subprocess.run(
    ["bash", "-c", f"source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true; {py_bin} -B -"],
    input=stk_code, capture_output=True, text=True, timeout=60, env=env_s,
)
so_stk = (p_stk.stdout or "").replace("\r", "")
stack = json.loads(so_stk.split("BST\n", 1)[1].split("EST", 1)[0].strip()) if "BST\n" in so_stk and "EST" in so_stk else {"rc": p_stk.returncode, "err": (p_stk.stderr or "")[-250:]}

# 3. Discover all 16 worker hosts from VC_WORKER_HOSTS (fallback to ranktable server_id/host_ip)
rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
vc_hosts = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
node_map = {}
for d in rt.get("rank_list", []):
    rid = int(d["rank_id"])
    ni = rid // 8
    if ni not in node_map:
        l1 = next((str(lv.get("net_instance_id")) for lv in d.get("level_list", []) if int(lv.get("net_layer")) == 1), "")
        h = str(d.get("server_id") or d.get("host_ip") or "")
        if not h and ni < len(vc_hosts):
            h = vc_hosts[ni]
        node_map[ni] = {"idx": ni, "host": h, "l1": l1}
workers = [node_map[i] for i in sorted(node_map)]

# 4. Pre-check all 16 workers idle FIRST (never touch pip on busy nodes)
idle_code = (
    "import json, os, subprocess\n"
    "smi = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
    "idle = sum(1 for ln in smi.splitlines() if 'No running processes found in NPU' in ln)\n"
    "eth0 = ''\n"
    "for ln in subprocess.run(['ip','-4','-o','addr','show','eth0'], capture_output=True, text=True, timeout=5).stdout.splitlines():\n"
    "  ps = ln.split()\n"
    "  if len(ps) >= 4: eth0 = ps[3].split('/')[0]\n"
    "print('BI'); print(json.dumps({'idle': idle, 'eth0': eth0, 'host': os.uname().nodename, 'busy': [l.strip()[:90] for l in smi.splitlines() if 'python' in l.lower() or 'clock' in l.lower()][:4] if idle != 8 else []})); print('EI')\n"
)

def _ssh(host, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{host}", cmd,
    ]

def chk_idle(w):
    av = [py_bin, "-B", "-"] if w["idx"] == 0 else _ssh(w["host"], f"{py_bin} -B -")
    try:
        r = subprocess.run(av, input=idle_code, capture_output=True, text=True, timeout=25)
        so = (r.stdout or "").replace("\r", "")
        if "BI\n" in so and "EI" in so:
            return w["idx"], {"ok": True, "l1": w["l1"][:16], **json.loads(so.split("BI\n", 1)[1].split("EI", 1)[0].strip())}
    except Exception as exc:
        return w["idx"], {"ok": False, "err": str(exc)[:120]}
    return w["idx"], {"ok": False, "rc": r.returncode}

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    idle_res = dict(ex.map(chk_idle, workers))

all_idle = len(idle_res) == 16 and all(v.get("ok") and v.get("idle") == 8 for v in idle_res.values())
whl_res = {}
topo_res = {}
if assets["wheel"].get("sha_ok") and all_idle:
    inst_code = (
        "import importlib.metadata as md, json, os, subprocess, sys\n"
        "try:\n"
        "  v = md.version('tilexr-straggler')\n"
        "except Exception:\n"
        "  v = ''\n"
        f"if v != {exp_ver!r}:\n"
        f"  subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '--force-reinstall', {str(whl_p)!r}], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "  v = md.version('tilexr-straggler')\n"
        "os.environ['RANK_TABLE_FILE'] = '/user/config/jobstart_hccl.json'\n"
        "from tilexr_straggler import _topology as t\n"
        "r0 = int(os.environ.get('NODE_IDX', '0')) * 8\n"
        "row = t.local_row(r0, 128, 0)\n"
        "print('BV'); print(json.dumps({'ver': v, 'pod': row.get('pod'), 'host': row.get('host')})); print('EV')\n"
    )
    def do_inst(w):
        idx = w["idx"]
        cmd = f"NODE_IDX={idx} {py_bin} -B -"
        av = ["bash", "-c", cmd] if idx == 0 else _ssh(w["host"], cmd)
        try:
            r = subprocess.run(av, input=inst_code, capture_output=True, text=True, timeout=90)
            so = (r.stdout or "").replace("\r", "")
            if "BV\n" in so and "EV" in so:
                d = json.loads(so.split("BV\n", 1)[1].split("EV", 1)[0].strip())
                return str(idx), d
            return str(idx), {"rc": r.returncode, "err": (r.stderr or "")[-180:]}
        except Exception as exc:
            return str(idx), {"err": str(exc)[:140]}
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        res_map = dict(ex.map(do_inst, workers))
    whl_res = {k: v.get("ver") for k, v in res_map.items()}
    topo_res = {k: {"pod": v.get("pod"), "err": v.get("err")} for k, v in res_map.items() if k in ("0", "7", "8", "15") or v.get("ver") != exp_ver}

# Compact worker_ips list to feed subsequent 128P runs
w_list = [{"idx": i, "ip": idle_res[i].get("eth0", ""), "host": workers[i]["host"], "l1": workers[i]["l1"][:16]} for i in sorted(idle_res)]

print("BP128")
print(json.dumps({
    "assets": assets,
    "stack": stack,
    "ref_args_len": len(ref_args),
    "ref_args": ref_args,
    "all_16_idle": all_idle,
    "idle_count": sum(1 for v in idle_res.values() if v.get("idle") == 8),
    "idle_bad": {str(k): {kk: vv for kk, vv in v.items() if kk in ("ok", "idle", "rc", "err", "busy")} for k, v in idle_res.items() if not (v.get("ok") and v.get("idle") == 8)},
    "wheel_versions_ok": sum(1 for v in whl_res.values() if v == exp_ver),
    "wheel_bad": {k: v for k, v in whl_res.items() if v != exp_ver},
    "topo_sample": topo_res,
    "workers": w_list,
    "rt_item0_keys": sorted(rt["rank_list"][0].keys()) if rt.get("rank_list") else [],
    "inherited_path_head": os.environ.get("PATH", "")[:240],
}))
print("EP128")
'''


def _clean(text: object, limit: int = 600) -> str:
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
        cfg_json = json.dumps(args["cfg"], ensure_ascii=True)
        cmd = [
            ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "LogLevel=ERROR", f"{args.get('entry_user', 'root')}@{args['entry_host']}",
            f"python3 -B - '{cfg_json}'",
        ]
        r = subprocess.run(cmd, input=REMOTE_PREP.encode("utf-8"), capture_output=True, timeout=240, creationflags=NO_WIN)
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BP128\n" in so and "EP128" in so:
            sys.stdout.write(so.split("BP128\n", 1)[1].split("EP128", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 400), "tail": _clean(so[-400:], 400)}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
