#!/usr/bin/env python3
"""Generic balanced 2-superpod zero-env Gloo + rdma_ndr hierarchical clock & recalibration smoke."""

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

CHILD_PY = r"""import os, sys, time
import torch, torch.distributed as dist, torch_npu
from tilexr_straggler import training_session

cap_dir = sys.argv[1]
lr = int(os.environ["LOCAL_RANK"])
torch_npu.npu.set_device(lr)
dist.init_process_group(backend="gloo")
with training_session(capture_dir=cap_dir, step_every=1) as gate:
    for s in range(1, 6):
        gate.on_step_begin(s)
        time.sleep(0.05)
dist.destroy_process_group()
"""

REMOTE_ORCH = r'''import concurrent.futures, json, os, re, shlex, shutil, signal, socket, statistics, subprocess, sys, threading, time
from pathlib import Path

cfg = json.loads(sys.argv[1])
child_code = cfg["child_code"]
run_root = Path(cfg["run_root"])
if run_root.exists():
    shutil.rmtree(run_root)
log_dir = run_root / "logs"
cap_dir = run_root / "capture"
log_dir.mkdir(parents=True, exist_ok=True)
py_bin = cfg["python_bin"]
py_dir = os.path.dirname(py_bin)
os.environ["PATH"] = f"{py_dir}:" + os.environ.get("PATH", "")

vc_hosts = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
by_rank = {int(str(d["rank_id"])): d for d in rt.get("rank_list", [])}
node_l1 = {}
for ni in range(len(vc_hosts)):
    d = by_rank[ni * 8]
    node_l1[ni] = next((str(lv.get("net_instance_id")) for lv in d.get("level_list", []) if int(lv.get("net_layer")) == 1), "")

def _ssh(host, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{host}", cmd,
    ]

chk_code = (
    "import json, os, re, subprocess\n"
    "s = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
    "idle = sum(1 for l in s.splitlines() if 'No running processes found in NPU' in l)\n"
    "busy = []\n"
    "for l in s.splitlines():\n"
    "  t = l.strip()\n"
    "  if t.startswith('|') and re.search(r'\\|\\s*\\d+\\s+\\|\\s*\\d+\\s+\\|', t) and 'No running' not in t:\n"
    "    busy.append(t[:80])\n"
    "eth0 = ''\n"
    "for l in subprocess.run(['ip','-4','-o','addr','show','eth0'], capture_output=True, text=True, timeout=5).stdout.splitlines():\n"
    "  ps = l.split()\n"
    "  if len(ps) >= 4: eth0 = ps[3].split('/')[0]\n"
    "hk = os.path.isfile('/root/.ssh/id_rsa')\n"
    "print('BC'); print(json.dumps({'idle': idle, 'eth0': eth0, 'hk': hk, 'busy0': busy[0] if busy else ''})); print('EC')\n"
)

def chk(item):
    i, h = item
    av = [py_bin, "-B", "-"] if i == 0 else _ssh(h, f"{py_bin} -B -")
    try:
        r = subprocess.run(av, input=chk_code, capture_output=True, text=True, timeout=20)
        so = (r.stdout or "").replace("\r", "")
        if "BC\n" in so and "EC" in so:
            return i, {"ok": True, "host": h, "l1": node_l1[i], **json.loads(so.split("BC\n", 1)[1].split("EC", 1)[0].strip())}
    except Exception as exc:
        return i, {"ok": False, "err": str(exc)[:100]}
    return i, {"ok": False, "rc": r.returncode}

with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    chk_res = dict(ex.map(chk, enumerate(vc_hosts)))

busy_info = {str(i): {"idle": v.get("idle"), "l1": node_l1[i][:8], "busy0": v.get("busy0", "")} for i, v in sorted(chk_res.items()) if not (v.get("ok") and v.get("idle") == 8)}
l1_groups = {}
for i, v in sorted(chk_res.items()):
    if v.get("ok") and v.get("idle") == 8 and v.get("eth0"):
        l1_groups.setdefault(v["l1"], []).append(i)

if len(l1_groups) < 2:
    print("B128G"); print(json.dumps({"aborted": "need_2_idle_superpods", "busy_info": busy_info, "l1_idle_counts": {k[:8]: len(vs) for k, vs in l1_groups.items()}})); print("E128G"); sys.exit(0)

# Pick largest balanced power-of-2 pair across the 2 superpods (prefer 8+8=128P, 4+4=64P, 2+2=32P, 1+1=16P)
sp_keys = sorted(l1_groups.keys())
min_per_sp = min(len(l1_groups[sp_keys[0]]), len(l1_groups[sp_keys[1]]))
max_k = int(cfg.get("max_per_sp", 8))
per_sp = next(k for k in (8, 4, 2, 1) if k <= min_per_sp and k <= max_k)
# Prefer worker-0 as master if idle in sp0
sp0_idle = sorted(l1_groups[sp_keys[0]])
sp1_idle = sorted(l1_groups[sp_keys[1]])
chosen_idxs = sp0_idle[:per_sp] + sp1_idle[:per_sp]
world_size = len(chosen_idxs) * 8

# Slice ranktable preserving exact L0/L1/L3 IDs
rl_sub = []
rid = 0
for wi in chosen_idxs:
    for dev_i in range(8):
        orig = dict(by_rank[wi * 8 + dev_i])
        orig["rank_id"] = str(rid)
        rl_sub.append(orig)
        rid += 1
rt_sub = dict(rt)
rt_sub["rank_count"] = str(len(rl_sub))
rt_sub["rank_list"] = rl_sub
rt_path = run_root / "jobstart_hccl_sub.json"
rt_path.write_text(json.dumps(rt_sub), encoding="utf-8")

master_idx = chosen_idxs[0]
master_addr = chk_res[master_idx]["eth0"]
master_port = int(cfg.get("master_port", 29921))

plib = subprocess.run(["tilexr-straggler", "probe-lib"], capture_output=True, text=True, timeout=15).stdout.strip()
child_path = run_root / "run_xsp_g.py"
child_path.write_text(child_code, encoding="utf-8")

ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
unsets = [
    "IBV_DRIVERS", "RDMAV_DRIVERS", "TILEXR_RDMA_MODE", "TILEXR_RDMA_FALLBACK_NDR",
    "TILEXR_RDMA_DEVICE", "TILEXR_RDMA_PORT", "TILEXR_RDMA_GID_INDEX", "TILEXR_RDMA_DB_MODE",
    "TILEXR_RDMA_DMA_MODE", "TILEXR_CLOCK_INTER_POD_BACKEND", "TILEXR_CLOCK_TRANSPORT",
    "TILEXR_DYNAMIC_SYNC_INTERVAL", "TILEXR_DYNAMIC_RECALIBRATE_EVERY_STEPS",
]

abort_evt = threading.Event()
def run_one(item):
    nr, wi = item
    h = vc_hosts[wi]
    lf = log_dir / f"node{nr}.log"
    plog = f"/tmp/tilexr/gxsp_plog_n{nr}"
    lines = [
        "set -uo pipefail",
        f"mkdir -p {plog!r} {str(log_dir)!r}",
        "source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
        *ascend_exports,
        *[f"unset {k} || true" for k in unsets],
        f"export ASCEND_PROCESS_LOG_PATH={plog!r}",
        f"export RANK_TABLE_FILE={str(rt_path)!r}",
        "export GLOO_SOCKET_IFNAME=eth0",
        "export PYTHONUNBUFFERED=1",
        f"export LD_PRELOAD={plib!r}",
        "export TILEXR_DYNAMIC_RECALIBRATE_EVERY_STEPS=2",
        f"env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_)' | sort > {shlex.quote(str(log_dir / f'env{nr}.txt'))} || true",
        f"{py_dir}/torchrun --nnodes={len(chosen_idxs)} --nproc_per_node=8 --node_rank={nr} --master_addr={master_addr} --master_port={master_port} {shlex.quote(str(child_path))} {shlex.quote(str(cap_dir))} >{shlex.quote(str(lf))} 2>&1",
        "RC=$?",
        'echo "__RC=$RC"',
        "exit $RC",
    ]
    script = "\n".join(lines) + "\n"
    av = ["bash", "-s"] if wi == 0 else _ssh(h, "bash -s")
    t0 = time.monotonic()
    p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    p.stdin.write(script)
    p.stdin.close()
    deadline = t0 + 180
    rc_raw = 0
    while p.poll() is None:
        if abort_evt.is_set() or time.monotonic() > deadline:
            rc_raw = 124 if time.monotonic() > deadline else 125
            try: os.killpg(p.pid, signal.SIGTERM)
            except OSError: pass
            time.sleep(1.5)
            if p.poll() is None:
                try: os.killpg(p.pid, signal.SIGKILL)
                except OSError: pass
            break
        time.sleep(0.4)
    try: so, _ = p.communicate(timeout=5)
    except Exception: so = ""
    m = re.search(r"__RC=(\d+)", so or "")
    rc = int(m.group(1)) if m else (rc_raw or p.returncode)
    if rc != 0:
        abort_evt.set()
    return str(nr), {"wi": wi, "rc": rc, "wall_s": round(time.monotonic() - t0, 2)}

t0_all = time.monotonic()
with concurrent.futures.ThreadPoolExecutor(max_workers=len(chosen_idxs)) as ex:
    nodes = dict(ex.map(run_one, enumerate(chosen_idxs)))
wall_s = round(time.monotonic() - t0_all, 2)
all_ok = all(v["rc"] == 0 for v in nodes.values())

clk_summary = {}
fail_tails = {}
env0 = (log_dir / "env0.txt").read_text(errors="replace").splitlines() if (log_dir / "env0.txt").is_file() else []
if all_ok:
    half = world_size // 2
    err_spa, err_spb, err_all = [], [], []
    l1_backends, l1_transports, cal_lens, gens_all, idents = set(), set(), set(), set(), set()
    pause_all, repub_ms = [], []
    samples = {}
    for r in range(world_size):
        cj = cap_dir / f"rank{r}" / "clock.json"
        if not cj.is_file():
            continue
        d = json.loads(cj.read_text(encoding="utf-8"))
        en = d.get("error_ns")
        if isinstance(en, (int, float)):
            err_all.append(en)
            (err_spa if r < half else err_spb).append(en)
        for dm in d.get("domains", []):
            if dm.get("level") == 1:
                l1_backends.add(dm.get("backend"))
                l1_transports.add(dm.get("transport"))
        cals = d.get("calibrations") or []
        cal_lens.add(len(cals))
        gens_all.add(tuple(c.get("generation") for c in cals))
        idents.add(d.get("identity"))
        for ev in d.get("dynamic_events") or []:
            if isinstance(ev.get("pause_ms"), (int, float)):
                pause_all.append(float(ev["pause_ms"]))
            rc_ev = (ev.get("results") or {}).get("recalibrate") or {}
            if isinstance(rc_ev.get("republish_ns"), (int, float)):
                repub_ms.append(rc_ev["republish_ns"] / 1e6)
        if r in (0, 1, half - 1, half, half + 1, world_size - 1):
            samples[str(r)] = {
                "error_ns": en,
                "timings_ns": d.get("timings_ns", {}),
                "domains": [{k: dm.get(k) for k in ("level", "leader", "transport", "backend", "error_cycles", "create_ns", "measure_ns", "destroy_ns")} for dm in d.get("domains", [])],
                "cal_len": len(cals),
                "dyn_steps": [ev.get("step") for ev in (d.get("dynamic_events") or [])],
            }
    def _mm(arr):
        return {"n": len(arr), "min": round(min(arr), 3), "median": round(statistics.median(arr), 3), "max": round(max(arr), 3)} if arr else None
    clk_summary = {
        "clk_count": len(err_all),
        "l1_backends": sorted(str(x) for x in l1_backends),
        "l1_transports": sorted(str(x) for x in l1_transports),
        "cal_lens": sorted(cal_lens),
        "gens_uniform": len(gens_all) == 1,
        "identity_uniform": len(idents) == 1,
        "error_ns_spa": _mm(err_spa),
        "error_ns_spb": _mm(err_spb),
        "error_ns_all": _mm(err_all),
        "pause_ms": _mm(pause_all),
        "republish_ms": _mm(repub_ms),
        "samples": samples,
    }
else:
    for nr, info in sorted(nodes.items()):
        if info["rc"] != 0:
            lp = log_dir / f"node{nr}.log"
            if lp.is_file():
                fail_tails[nr] = lp.read_text(encoding="utf-8", errors="replace")[-600:]
            if len(fail_tails) >= 2:
                break

with concurrent.futures.ThreadPoolExecutor(max_workers=len(chosen_idxs)) as ex:
    post_res = dict(ex.map(chk, [(i, vc_hosts[i]) for i in chosen_idxs]))

print("B128G")
print(json.dumps({
    "world_size": world_size,
    "per_sp": per_sp,
    "chosen_indices": chosen_idxs,
    "busy_info": busy_info,
    "env0": env0,
    "all_ok": all_ok,
    "wall_s": wall_s,
    "port": master_port,
    "node_rcs": {k: v["rc"] for k, v in sorted(nodes.items(), key=lambda kv: int(kv[0]))},
    "post_idle_ok": sum(1 for v in post_res.values() if v.get("ok") and v.get("idle") == 8),
    "clk_summary": clk_summary,
    "fail_tails": fail_tails,
}))
print("E128G")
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
        cfg = dict(args["cfg"])
        cfg["child_code"] = CHILD_PY
        cfg_json = json.dumps(cfg, ensure_ascii=True)
        py_bin = cfg["python_bin"]
        b64_cfg = base64.b64encode(cfg_json.encode("utf-8")).decode("ascii")
        b64_orch = base64.b64encode(REMOTE_ORCH.encode("utf-8")).decode("ascii")
        wrap = (
            f"import base64, subprocess, sys\n"
            f"code = base64.b64decode({b64_orch!r}).decode('utf-8')\n"
            f"cfg = base64.b64decode({b64_cfg!r}).decode('utf-8')\n"
            f"r = subprocess.run([sys.executable, '-B', '-c', code, cfg], capture_output=False)\n"
            f"sys.exit(r.returncode)\n"
        )
        cmd = [
            ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=10",
            "-o", "LogLevel=ERROR", f"{args.get('entry_user', 'root')}@{args['entry_host']}",
            f"{py_bin} -B -",
        ]
        r = subprocess.run(cmd, input=wrap.encode("utf-8"), capture_output=True, timeout=300, creationflags=NO_WIN)
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "B128G\n" in so and "E128G" in so:
            sys.stdout.write(so.split("B128G\n", 1)[1].split("E128G", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 400), "tail": _clean(so[-400:], 400)}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
