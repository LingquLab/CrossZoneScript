#!/usr/bin/env python3
"""Generic silent-SSH 128P (16-node, 2-SP) zero-env Gloo + rdma_ndr hierarchical clock & recalibration smoke."""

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

CHILD_PY = r"""import json, os, sys, time
import torch, torch.distributed as dist, torch_npu
from tilexr_straggler import training_session

cap_dir = sys.argv[1]
lr = int(os.environ["LOCAL_RANK"])
rk = int(os.environ["RANK"])
torch_npu.npu.set_device(lr)
dist.init_process_group(backend="gloo")
with training_session(capture_dir=cap_dir, step_every=1) as gate:
    for s in range(1, 6):
        gate.on_step_begin(s)
        time.sleep(0.05)
dist.destroy_process_group()
"""

REMOTE_ORCH = r'''import concurrent.futures, json, os, re, shlex, signal, socket, statistics, subprocess, sys, threading, time
from pathlib import Path

cfg = json.loads(sys.argv[1])
child_code = cfg["child_code"]
run_root = Path(cfg["run_root"])
if run_root.exists():
    import shutil
    shutil.rmtree(run_root)
log_dir = run_root / "logs"
cap_dir = run_root / "capture"
log_dir.mkdir(parents=True, exist_ok=True)
py_bin = cfg["python_bin"]
py_dir = os.path.dirname(py_bin)
os.environ["PATH"] = f"{py_dir}:" + os.environ.get("PATH", "")

# Discover 16 workers from VC_WORKER_HOSTS
vc_hosts = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
assert len(vc_hosts) == 16, f"expected 16 workers, got {len(vc_hosts)}"
w_ips = cfg["worker_ips"]
master_addr = w_ips[0]
with socket.socket() as s:
    s.bind(("0.0.0.0", 0))
    master_port = int(cfg.get("master_port", 29911))

def _ssh(host, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{host}", cmd,
    ]

# Pre-check 16 workers idle
chk_code = "import subprocess; s=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout; print('I='+str(sum(1 for l in s.splitlines() if 'No running processes found in NPU' in l)))"
def chk(item):
    i, h = item
    av = [py_bin, "-B", "-"] if i == 0 else _ssh(h, f"{py_bin} -B -")
    r = subprocess.run(av, input=chk_code, capture_output=True, text=True, timeout=20)
    return i, "I=8" in (r.stdout or "")
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    chk_res = dict(ex.map(chk, enumerate(vc_hosts)))
if not all(chk_res.values()):
    print("B128G"); print(json.dumps({"aborted": "not_idle", "bad": [i for i, ok in chk_res.items() if not ok]})); print("E128G"); sys.exit(0)

plib = subprocess.run(["tilexr-straggler", "probe-lib"], capture_output=True, text=True, timeout=15).stdout.strip()
child_path = run_root / "run_128g.py"
child_path.write_text(child_code, encoding="utf-8")

# Inherit Ascend env cleanly from worker-0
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
    nr, h = item
    lf = log_dir / f"node{nr}.log"
    plog = f"/tmp/tilexr/g128_plog_n{nr}"
    lines = [
        "set -uo pipefail",
        f"mkdir -p {plog!r} {str(log_dir)!r}",
        "source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
        *ascend_exports,
        *[f"unset {k} || true" for k in unsets],
        f"export ASCEND_PROCESS_LOG_PATH={plog!r}",
        "export RANK_TABLE_FILE=/user/config/jobstart_hccl.json",
        "export GLOO_SOCKET_IFNAME=eth0",
        "export PYTHONUNBUFFERED=1",
        f"export LD_PRELOAD={plib!r}",
        "export TILEXR_DYNAMIC_RECALIBRATE_EVERY_STEPS=2",
        f"{py_dir}/torchrun --nnodes=16 --nproc_per_node=8 --node_rank={nr} --master_addr={master_addr} --master_port={master_port} {shlex.quote(str(child_path))} {shlex.quote(str(cap_dir))} >{shlex.quote(str(lf))} 2>&1",
        "RC=$?",
        'echo "__RC=$RC"',
        "exit $RC",
    ]
    script = "\n".join(lines) + "\n"
    av = ["bash", "-s"] if nr == 0 else _ssh(h, "bash -s")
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
    return str(nr), {"rc": rc, "wall_s": round(time.monotonic() - t0, 2)}

t0_all = time.monotonic()
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    nodes = dict(ex.map(run_one, enumerate(vc_hosts)))
wall_s = round(time.monotonic() - t0_all, 2)
all_ok = all(v["rc"] == 0 for v in nodes.values())

# Aggregate 128-rank clock.json
clk_summary = {}
fail_tails = {}
if all_ok:
    err_l0 = []
    err_all = []
    err_spb = []
    l1_backends = set()
    l1_transports = set()
    cal_lens = set()
    gens_all = set()
    idents = set()
    pause_all = []
    repub_ms = []
    samples = {}
    for r in range(128):
        cj = cap_dir / f"rank{r}" / "clock.json"
        if not cj.is_file():
            continue
        d = json.loads(cj.read_text(encoding="utf-8"))
        en = d.get("error_ns")
        if isinstance(en, (int, float)):
            err_all.append(en)
            if r < 64: err_l0.append(en)
            else: err_spb.append(en)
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
        if r in (0, 1, 63, 64, 65, 127):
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
        "error_ns_spa": _mm(err_l0),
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
                txt = lp.read_text(encoding="utf-8", errors="replace")
                fail_tails[nr] = txt[-600:]
            if len(fail_tails) >= 2:
                break

# Post-check 16 workers idle
with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
    post_res = dict(ex.map(chk, enumerate(vc_hosts)))

print("B128G")
print(json.dumps({
    "all_ok": all_ok,
    "wall_s": wall_s,
    "port": master_port,
    "node_rcs": {k: v["rc"] for k, v in sorted(nodes.items(), key=lambda kv: int(kv[0]))},
    "post_idle_ok": sum(1 for ok in post_res.values() if ok),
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
        cmd = [
            ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=10",
            "-o", "LogLevel=ERROR", f"{args.get('entry_user', 'root')}@{args['entry_host']}",
            f"{py_bin} -B - '{cfg_json}'",
        ]
        # Pass JSON via stdin wrapper so long args never hit shell quoting issues
        b64_cfg = base64.b64encode(cfg_json.encode("utf-8")).decode("ascii")
        b64_orch = base64.b64encode(REMOTE_ORCH.encode("utf-8")).decode("ascii")
        wrap = (
            f"import base64, subprocess, sys\n"
            f"code = base64.b64decode({b64_orch!r}).decode('utf-8')\n"
            f"cfg = base64.b64decode({b64_cfg!r}).decode('utf-8')\n"
            f"r = subprocess.run([sys.executable, '-B', '-c', code, cfg], capture_output=False)\n"
            f"sys.exit(r.returncode)\n"
        )
        cmd[-1] = f"{py_bin} -B -"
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
