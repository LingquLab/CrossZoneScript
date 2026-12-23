#!/usr/bin/env python3
"""Executed on worker-0: orchestrates 8-node (2 supernodes x 32P) Dispatch bandwidth benchmark."""
import base64, concurrent.futures, datetime as dt, glob, json, os, shlex, subprocess, sys, time

USER = "d00943142"
JOB_NAME = "ma-job-4f641ec7-305a-4eee-9f78-2b663351d044"
REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-47073edb"
BIN_DIR = f"{REPO}/bin"
INSTALL_DIR = f"{REPO}/install"
TRAIN_PY = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_BIN = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"
EID_ROOTINFO = f"/tmp/tilexr/{USER}/{JOB_NAME}/hccl_rootinfo_eid.json"
WORKERS = json.loads("__WORKERS_JSON_B64__")
COMM_IP = WORKERS[0]["ip"]


def run_on_node(w, cmd, timeout=300):
    if w["name"] == "worker-0":
        p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    else:
        ssh_cmd = [
            "ssh", "-n", "-p", str(w["ssh_port"]),
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            f"root@{w['ssh_target']}", cmd,
        ]
        p = subprocess.run(ssh_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def run_all(cmd_fn, timeout=300):
    out = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(WORKERS)) as ex:
        futs = {ex.submit(run_on_node, w, cmd_fn(w), timeout): w["name"] for w in WORKERS}
        for fut, wname in futs.items():
            try:
                rc, so, se = fut.result()
                out[wname] = {"rc": rc, "stdout": so, "stderr": se}
            except Exception as exc:
                out[wname] = {"rc": -1, "stdout": "", "stderr": str(exc)}
    return out


def prepare_eid_rootinfo():
    py = f"""
import json, os
dst = {EID_ROOTINFO!r}
os.makedirs(os.path.dirname(dst), exist_ok=True)
ri = json.load(open("/etc/hccl_rootinfo.json"))
for item in (ri.get("rank_list") or []):
    new_levels = []
    for lv in (item.get("level_list") or []):
        addrs = [a for a in (lv.get("rank_addr_list") or []) if a.get("addr_type") == "EID"]
        if addrs:
            lv2 = dict(lv)
            lv2["rank_addr_list"] = addrs
            new_levels.append(lv2)
    item["level_list"] = new_levels
tmp = dst + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(ri, f)
os.replace(tmp, dst)
print("__RI_OK__")
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_all(lambda w: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=30)
    ok = all(r["rc"] == 0 and "__RI_OK__" in r["stdout"] for r in res.values())
    return ok, {w: r["rc"] for w, r in res.items()}


def stop_train_only():
    py = f"""
import json, os, signal, subprocess, time
TRAIN_PY = {TRAIN_PY!r}
pids = []
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{{pid}}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if any(TRAIN_PY in a for a in argv):
            pids.append(pid)
    except Exception:
        pass
p = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{{f=1;next}} f && /^\\| [0-9]/{{print $4}}'", shell=True, capture_output=True, text=True)
npu_pids = [int(x) for x in p.stdout.split() if x.isdigit()]
foreign = [pid for pid in npu_pids if pid not in pids]
if foreign:
    print("__STOP__" + json.dumps({{"ok": False, "reason": "foreign_npu_procs", "foreign_pids": foreign, "train_pids": pids}}))
    raise SystemExit(2)
for pid in pids:
    try: os.kill(pid, signal.SIGTERM)
    except ProcessLookupError: pass
deadline = time.monotonic() + 12.0
while time.monotonic() < deadline:
    if not [pid for pid in pids if os.path.exists(f"/proc/{{pid}}")]:
        break
    time.sleep(0.5)
for pid in [pid for pid in pids if os.path.exists(f"/proc/{{pid}}")]:
    try: os.kill(pid, signal.SIGKILL)
    except ProcessLookupError: pass
time.sleep(1.5)
p2 = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{{f=1;next}} f && /^\\| [0-9]/{{print $4}}'", shell=True, capture_output=True, text=True)
rem = [int(x) for x in p2.stdout.split() if x.isdigit()]
print("__STOP__" + json.dumps({{"ok": len(rem) == 0, "stopped": len(pids), "remaining_npu_pids": rem}}))
if rem:
    raise SystemExit(1)
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_all(lambda w: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    out = {}
    ok = True
    for w, r in res.items():
        info = None
        for ln in r["stdout"].splitlines():
            if "__STOP__" in ln:
                info = json.loads(ln.split("__STOP__", 1)[1])
        out[w] = info or {"ok": False, "rc": r["rc"], "err": r["stderr"][-200:]}
        if not out[w].get("ok"):
            ok = False
    return ok, out


def restore_train():
    py = f"""
import json, os, signal, subprocess, time
TRAIN_PY = {TRAIN_PY!r}
TRAIN_DIR = {TRAIN_DIR!r}
TRAIN_BIN = {TRAIN_BIN!r}
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{{pid}}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if argv and ("urma_bench" in argv[0] or "run_dispatch.py" in " ".join(argv)):
            os.kill(pid, signal.SIGKILL)
    except Exception:
        pass
time.sleep(1.0)
existing = set()
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{{pid}}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if any(TRAIN_PY in a for a in argv) and len(argv) >= 3 and argv[2].isdigit():
            existing.add(int(argv[2]))
    except Exception:
        pass
started = []
for dev in range(8):
    if dev in existing:
        continue
    log_path = f"{{TRAIN_DIR}}/rank{{dev}}.log"
    with open(log_path, "ab") as lf, open(os.devnull, "rb") as dn:
        subprocess.Popen(
            [TRAIN_BIN, TRAIN_PY, str(dev), "43200"],
            cwd="/root", stdin=dn, stdout=lf, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    started.append(dev)
time.sleep(4.0)
alive = []
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{{pid}}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if any(TRAIN_PY in a for a in argv) and len(argv) >= 3 and argv[2].isdigit():
            alive.append(int(argv[2]))
    except Exception:
        pass
alive = sorted(set(alive))
print("__RESTORE__" + json.dumps({{"ok": len(alive) == 8, "started": started, "alive_devs": alive}}))
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_all(lambda w: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    out = {}
    ok = True
    for w, r in res.items():
        info = None
        for ln in r["stdout"].splitlines():
            if "__RESTORE__" in ln:
                info = json.loads(ln.split("__RESTORE__", 1)[1])
        out[w] = info or {"ok": False, "rc": r["rc"], "err": r["stderr"][-200:]}
        if not out[w].get("ok"):
            ok = False
    return ok, out


def run_phase(run_root, phase_name, port, env_extra, bench_args, timeout):
    def make_cmd(w):
        wname = w["name"]
        node_idx = w["node_index"]
        out_dir = f"{run_root}/nodes/{wname}/results/{phase_name}"
        local_tmp = f"/tmp/tilexr/{USER}/{JOB_NAME}/{phase_name}"
        env_all = {"TILEXR_UDMA_ROOTINFO_PATH": EID_ROOTINFO, **env_extra}
        env_lines = "\n".join(f"export {k}={shlex.quote(str(v))}" for k, v in env_all.items())
        sh = (
            "set -euo pipefail\n"
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
            "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
            f'export LD_LIBRARY_PATH="{INSTALL_DIR}/lib64:{INSTALL_DIR}/lib:${{LD_LIBRARY_PATH:-}}"\n'
            f'export PYTHONPYCACHEPREFIX="{local_tmp}/pycache"\n'
            f'export ASCEND_PROCESS_LOG_PATH="{local_tmp}/plog"\n'
            f'export ASCEND_CACHE_PATH="{local_tmp}/jit_cache"\n'
            f'mkdir -p "{out_dir}" "{local_tmp}/pycache" "{local_tmp}/plog" "{local_tmp}/jit_cache"\n'
            + env_lines + "\n"
            f'python3 "{REPO}/tools/urma_coalesce_bench/run_dispatch.py" '
            f'--build "{BIN_DIR}" --output "{out_dir}" '
            f'--nodes 8 --node-index {node_idx} --comm-ip {COMM_IP} --port {port} '
            + " ".join(bench_args)
            + f' > "{local_tmp}/runner.log" 2>&1\n'
            + 'echo "__BENCH_DONE__"\n'
        )
        b64 = base64.b64encode(sh.encode()).decode("ascii")
        return f"echo '{b64}' | base64 -d | bash"
    return run_all(make_cmd, timeout=timeout)


def get_diag(run_root, phase_name):
    d = {}
    for wname, rank in [("worker-0", 0), ("worker-8", 32)]:
        w = next(x for x in WORKERS if x["name"] == wname)
        cmd = (
            f"tail -n 25 /tmp/tilexr/{USER}/{JOB_NAME}/{phase_name}/runner.log "
            f"{run_root}/nodes/{wname}/results/{phase_name}/batches/qp*/rank{rank}.log 2>/dev/null | tail -c 1400"
        )
        _, so, _ = run_on_node(w, cmd, timeout=20)
        d[wname] = so.strip()[-1200:]
    return d


def collect_results(run_root, phase_name):
    root = f"{run_root}/nodes/worker-0/results/{phase_name}"
    rows = []
    for p in sorted(glob.glob(root + "/*/result.json")):
        d = json.load(open(p))
        c = d["case"]
        bw = d["bandwidth_gb_s_per_rank"]
        us = d["slowest_rank_us"]
        rows.append({
            "gm": c["group_mode"],
            "bs": c["bs"],
            "rb": c["row_bytes"],
            "mt": c["mesh_transport"],
            "p50_us": round(us["p50"], 2),
            "min_us": round(us["min"], 2),
            "max_us": round(us["max"], 2),
            "tot_p50": round(bw["total"]["p50"], 3),
            "tot_mean": round(bw["total"]["mean"], 3),
            "clos_p50": round(bw.get("clos", {}).get("p50", 0.0), 3),
            "mesh_p50": round(bw.get("fullmesh", {}).get("p50", 0.0), 3),
            "sq_bb": d["max_sq_bb_per_qp"],
            "cqes": d["max_cqes_per_qp"],
            "slots": d["source_slots_min_rank"],
        })
    return rows


t0 = time.monotonic()
ts = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
run_root = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/{ts}_cross_supernode_bw"

report = {
    "ok": False,
    "run_root": run_root,
    "selected_workers": [{"node_index": w["node_index"], "worker": w["name"], "host": w["host"], "ip": w["ip"]} for w in WORKERS],
    "smoke_attempts": [],
    "results_urma": [],
    "results_mem": [],
}

stopped = False
try:
    ri_ok, ri_rcs = prepare_eid_rootinfo()
    report["eid_rootinfo"] = {"ok": ri_ok, "rcs": ri_rcs}
    if not ri_ok:
        raise RuntimeError("Failed to prepare EID-filtered rootinfo")

    stop_ok, stop_detail = stop_train_only()
    report["stop_train"] = {"ok": stop_ok, "detail": stop_detail}
    if not stop_ok:
        raise RuntimeError("Failed to stop train.py cleanly")
    stopped = True

    smoke_args = [
        "--timeout", "90", "--bs", "512", "--row-bytes", "5120",
        "--qps", "16:8", "--mesh-transports", "urma", "--group-modes", "group32_interleaved",
    ]
    working_env = None
    candidates = [
        ("ipc1_memclock", {}, 28710),
        ("ipc0_rdmaclock", {"TILEXR_ENABLE_IPC": "0", "TILEXR_CLOCK_TRANSPORT": "rdma"}, 28720),
    ]
    for mode_name, env_extra, port in candidates:
        sres = run_phase(run_root, f"smoke_{mode_name}", port, env_extra, smoke_args, timeout=150)
        all_zero = all(r["rc"] == 0 and "__BENCH_DONE__" in r["stdout"] for r in sres.values())
        attempt = {"mode": mode_name, "env": env_extra, "ok": all_zero, "rcs": {w: r["rc"] for w, r in sres.items()}}
        if not all_zero:
            attempt["diag"] = get_diag(run_root, f"smoke_{mode_name}")
        report["smoke_attempts"].append(attempt)
        if all_zero:
            working_env = (mode_name, env_extra)
            break

    if not working_env:
        raise RuntimeError("All smoke modes failed")

    mode_name, env_extra = working_env
    report["working_mode"] = mode_name

    # Phase 1: Full URMA matrix (72 cases: 8 BS x 3 row_bytes x 3 group_modes)
    full_args = [
        "--timeout", "120",
        "--bs", "512", "1024", "1536", "2048", "2560", "3072", "3584", "4096",
        "--row-bytes", "5120", "5280", "10240",
        "--qps", "16:8",
        "--mesh-transports", "urma",
        "--group-modes", "group32_interleaved", "group32", "flat64",
    ]
    fres = run_phase(run_root, "full_urma", 28740, env_extra, full_args, timeout=600)
    full_ok = all(r["rc"] == 0 and "__BENCH_DONE__" in r["stdout"] for r in fres.values())
    report["full_urma_rcs"] = {w: r["rc"] for w, r in fres.items()}
    if not full_ok:
        report["full_urma_diag"] = get_diag(run_root, "full_urma")
    report["results_urma"] = collect_results(run_root, "full_urma")

    # Phase 2: If IPC worked, also measure intra-node FullMesh MTE (mem) for group32_interleaved (24 cases)
    if full_ok and mode_name == "ipc1_memclock":
        mem_args = [
            "--timeout", "120",
            "--bs", "512", "1024", "1536", "2048", "2560", "3072", "3584", "4096",
            "--row-bytes", "5120", "5280", "10240",
            "--qps", "16:8",
            "--mesh-transports", "mem",
            "--group-modes", "group32_interleaved",
        ]
        mres = run_phase(run_root, "full_mem", 28760, env_extra, mem_args, timeout=300)
        mem_ok = all(r["rc"] == 0 and "__BENCH_DONE__" in r["stdout"] for r in mres.values())
        report["full_mem_rcs"] = {w: r["rc"] for w, r in mres.items()}
        if not mem_ok:
            report["full_mem_diag"] = get_diag(run_root, "full_mem")
        report["results_mem"] = collect_results(run_root, "full_mem")

    report["ok"] = bool(full_ok and len(report["results_urma"]) == 72)
except Exception as exc:
    report["error"] = str(exc)
finally:
    if stopped:
        rest_ok, rest_detail = restore_train()
        report["restore_train"] = {"ok": rest_ok, "detail": rest_detail}
    report["elapsed_s"] = round(time.monotonic() - t0, 2)

print("__MA_JSON__" + json.dumps(report, ensure_ascii=False))
