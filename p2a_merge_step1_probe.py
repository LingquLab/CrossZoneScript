#!/usr/bin/env python3
"""Generic cross-job probe between SP-A job and SP-B subset of a second job; installs wheel on confirmed-idle SP-A."""

from __future__ import annotations

import argparse
import concurrent.futures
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

JOB_PROBE_PY = r'''import concurrent.futures, json, os, re, subprocess, sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
py_bin = cfg["python_bin"]
vc_hosts = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
by_rank = {int(str(d["rank_id"])): d for d in rt.get("rank_list", [])}

# Group nodes by L1 superpod ID
target_l1 = cfg.get("filter_l1_prefix", "")
nodes = []
for ni, h in enumerate(vc_hosts):
    d0 = by_rank[ni * 8]
    l1 = next((str(lv.get("net_instance_id")) for lv in d0.get("level_list", []) if int(lv.get("net_layer")) == 1), "")
    if target_l1 and not l1.startswith(target_l1):
        continue
    nodes.append({"idx": ni, "host": h, "l1": l1})

chk_code = (
    "import importlib.metadata as md, json, os, re, subprocess\n"
    "s = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
    "idle = sum(1 for l in s.splitlines() if 'No running processes found in NPU' in l)\n"
    "busy0 = next((l.strip()[:80] for l in s.splitlines() if l.strip().startswith('|') and re.search(r'\\|\\s*\\d+\\s+\\|\\s*\\d+\\s+\\|', l) and 'No running' not in l), '')\n"
    "eth0 = ''\n"
    "for l in subprocess.run(['ip','-4','-o','addr','show','eth0'], capture_output=True, text=True, timeout=5).stdout.splitlines():\n"
    "  ps = l.split()\n"
    "  if len(ps) >= 4: eth0 = ps[3].split('/')[0]\n"
    "ens0 = ''\n"
    "for l in subprocess.run(['ip','-4','-o','addr','show'], capture_output=True, text=True, timeout=5).stdout.splitlines():\n"
    "  ps = l.split()\n"
    "  if len(ps) >= 4 and (ps[1].startswith('ens') or ps[1].startswith('enp')): ens0 = ps[3].split('/')[0]; break\n"
    "try: ver = md.version('tilexr-straggler')\n"
    "except Exception: ver = None\n"
    "print('BJ'); print(json.dumps({'idle': idle, 'eth0': eth0, 'ens0': ens0, 'ver': ver, 'busy0': busy0})); print('EJ')\n"
)

def _ssh(h, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{h}", cmd,
    ]

def chk(n):
    av = [py_bin, "-B", "-"] if n["idx"] == 0 else _ssh(n["host"], f"{py_bin} -B -")
    try:
        r = subprocess.run(av, input=chk_code, capture_output=True, text=True, timeout=20)
        so = (r.stdout or "").replace("\r", "")
        if "BJ\n" in so and "EJ" in so:
            return n["idx"], {"ok": True, "host": n["host"], "l1": n["l1"], **json.loads(so.split("BJ\n", 1)[1].split("EJ", 1)[0].strip())}
    except Exception as exc:
        return n["idx"], {"ok": False, "err": str(exc)[:100]}
    return n["idx"], {"ok": False, "rc": r.returncode}

with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(nodes))) as ex:
    node_res = dict(ex.map(chk, nodes))

# Optionally install wheel on confirmed-idle nodes
whl_p = cfg.get("install_wheel")
exp_ver = cfg.get("expected_ver", "0.2.7")
if whl_p:
    inst_targets = [n for n in nodes if node_res.get(n["idx"], {}).get("ok") and node_res[n["idx"]].get("idle") == 8 and node_res[n["idx"]].get("ver") != exp_ver]
    inst_code = (
        "import importlib.metadata as md, subprocess, sys\n"
        f"subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '--force-reinstall', {whl_p!r}], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "print('BV=' + md.version('tilexr-straggler'))\n"
    )
    def do_inst(n):
        av = [py_bin, "-B", "-"] if n["idx"] == 0 else _ssh(n["host"], f"{py_bin} -B -")
        r = subprocess.run(av, input=inst_code, capture_output=True, text=True, timeout=90)
        m = re.search(r"BV=([^\s]+)", r.stdout or "")
        return n["idx"], m.group(1) if m else f"rc={r.returncode}"
    if inst_targets:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(inst_targets)) as ex:
            for ni, nv in ex.map(do_inst, inst_targets):
                node_res[ni]["ver"] = nv

# Verify swiglu_group on worker-0 if requested
stack = None
if cfg.get("check_stack"):
    sc = "import json, torch, torch_npu, cann_ops_nn; print('BS=' + json.dumps({'torch': torch.__version__, 'torch_npu': torch_npu.__version__, 'swiglu_group': hasattr(torch.ops.cann_ops_nn, 'swiglu_group')}))"
    r = subprocess.run(["bash", "-c", f"source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true; {py_bin} -B -"], input=sc, capture_output=True, text=True, timeout=60)
    m = re.search(r"BS=(\{.*\})", r.stdout or "")
    stack = json.loads(m.group(1)) if m else {"rc": r.returncode, "err": (r.stderr or "")[-200:]}

# Return schema sample of first matched rank (rank0 or node0)
sample_entry = by_rank[nodes[0]["idx"] * 8] if nodes else None
ping_res = None
if cfg.get("ping_peer"):
    pr = {}
    for lbl, ip in cfg["ping_peer"].items():
        if not ip: continue
        p = subprocess.run(["ping", "-c", "1", "-W", "2", ip], capture_output=True, text=True, timeout=5)
        rtt = p.stdout.split("time=", 1)[1].split()[0] if "time=" in p.stdout else ""
        pr[lbl] = {"rc": p.returncode, "rtt_ms": rtt}
    ping_res = pr

print("BMJ")
print(json.dumps({
    "nodes": {str(k): v for k, v in sorted(node_res.items())},
    "idle_nodes": [k for k, v in sorted(node_res.items()) if v.get("ok") and v.get("idle") == 8],
    "stack": stack,
    "sample_entry": sample_entry,
    "rt_top_keys": sorted(rt.keys()),
    "rt_version": rt.get("version"),
    "ping_res": ping_res,
}))
print("EMJ")
'''


def _clean(text: object, limit: int = 600) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def _run_job(ssh_bin, key_path, host, port, cfg):
    cfg_json = json.dumps(cfg, ensure_ascii=True)
    cmd = [
        ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(int(port)),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR", f"root@{host}", f"python3 -B - '{cfg_json}'",
    ]
    r = subprocess.run(cmd, input=JOB_PROBE_PY.encode("utf-8"), capture_output=True, timeout=180, creationflags=NO_WIN)
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BMJ\n" in so and "EMJ" in so:
        return {"ok": True, **json.loads(so.split("BMJ\n", 1)[1].split("EMJ", 1)[0].strip())}
    return {"ok": False, "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        host = args["entry_host"]
        key_path = args["key_path"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            fa = ex.submit(_run_job, ssh_bin, key_path, host, args["spa_port"], args["spa_cfg"])
            fb = ex.submit(_run_job, ssh_bin, key_path, host, args["spb_port"], args["spb_cfg"])
            ra, rb = fa.result(), fb.result()
        # Cross-job ping from SP-A worker-0 to first idle SP-B node
        ping_ab = None
        if ra.get("ok") and rb.get("ok") and rb.get("idle_nodes"):
            bi = str(rb["idle_nodes"][0])
            bn = rb["nodes"][bi]
            pcfg = {**args["spa_cfg"], "install_wheel": None, "check_stack": False, "filter_l1_prefix": "", "ping_peer": {"spb_eth0": bn.get("eth0"), "spb_ens0": bn.get("ens0")}}
            pr = _run_job(ssh_bin, key_path, host, args["spa_port"], pcfg)
            ping_ab = {"peer_idx": int(bi), "ping": pr.get("ping_res")}
        sys.stdout.write(json.dumps({"spa": ra, "spb": rb, "ping_a_to_b": ping_ab}, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
