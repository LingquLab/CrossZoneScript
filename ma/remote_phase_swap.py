#!/usr/bin/env python3
"""Executed on worker-0: rebuild urma_bench with TileXR Profiling (10b408f3) and run BS=1024 (24:8 & 16:8) on single-pod and dual-pod."""
import base64, concurrent.futures, datetime as dt, glob, json, os, subprocess, sys, time

USER = "d00943142"
JOB_NAME = "ma-job-4f641ec7-305a-4eee-9f78-2b663351d044"
OLD_REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-47073edb"
REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-10b408f3"
INSTALL_DIR = f"{OLD_REPO}/install"
BIN_DIR = f"{REPO}/bin"
TRAIN_PY = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_BIN = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"
EID_ROOTINFO = f"/tmp/tilexr/{USER}/{JOB_NAME}/hccl_rootinfo_eid.json"
ALL_WORKERS = json.loads("__WORKERS_JSON_B64__")
W_BY_NAME = {w["name"]: w for w in ALL_WORKERS}
COMM_IP = W_BY_NAME["worker-0"]["ip"]

SINGLE_POD = [f"worker-{i}" for i in range(8)]
DUAL_POD = ["worker-0", "worker-1", "worker-2", "worker-3", "worker-8", "worker-9", "worker-10", "worker-11"]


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


def run_group(wnames, cmd_fn, timeout=300):
    out = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(wnames)) as ex:
        futs = {ex.submit(run_on_node, W_BY_NAME[wn], cmd_fn(wn, idx), timeout): wn for idx, wn in enumerate(wnames)}
        for fut, wn in futs.items():
            try:
                rc, so, se = fut.result()
                out[wn] = {"rc": rc, "stdout": so, "stderr": se}
            except Exception as exc:
                out[wn] = {"rc": -1, "stdout": "", "stderr": str(exc)}
    return out


def rebuild_bench():
    local_build = f"/tmp/tilexr/{USER}/{JOB_NAME}/build-10b408f3"
    sh = (
        "set -euo pipefail\n"
        "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
        "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
        f'export TILEXR_INSTALL="{INSTALL_DIR}"\n'
        f'mkdir -p "{local_build}" "{BIN_DIR}.tmp"\n'
        f'cd "{REPO}"\n'
        f'cmake -S tools/urma_coalesce_bench -B "{local_build}" '
        '-DASCEND_HOME_PATH="$ASCEND_HOME_PATH" -DTILEXR_INSTALL="$TILEXR_INSTALL" '
        f'> "{local_build}/build.log" 2>&1\n'
        f'cmake --build "{local_build}" --target urma_bench -j16 >> "{local_build}/build.log" 2>&1\n'
        f'cp "{local_build}/urma_bench" "{BIN_DIR}.tmp/urma_bench"\n'
        f'cp "{local_build}/urma_coalesce_kernel.o" "{BIN_DIR}.tmp/urma_coalesce_kernel.o"\n'
        f'rm -rf "{BIN_DIR}" && mv "{BIN_DIR}.tmp" "{BIN_DIR}"\n'
        'echo "__REBUILD_OK__"\n'
    )
    b64 = base64.b64encode(sh.encode()).decode("ascii")
    rc, so, se = run_on_node(W_BY_NAME["worker-0"], f"echo '{b64}' | base64 -d | bash", timeout=240)
    if rc != 0 or "__REBUILD_OK__" not in so:
        _, tail, _ = run_on_node(W_BY_NAME["worker-0"], f"tail -n 30 '{local_build}/build.log' 2>/dev/null || true", timeout=20)
        raise RuntimeError(f"rebuild failed rc={rc}: {tail[-1000:]}")


def prepare_nodes(wnames):
    py = f"""
import json, os
assert os.access({BIN_DIR + '/urma_bench'!r}, os.X_OK)
assert os.path.isfile({BIN_DIR + '/urma_coalesce_kernel.o'!r})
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
print("__PREP_OK__")
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_group(wnames, lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=45)
    if not all(r["rc"] == 0 and "__PREP_OK__" in r["stdout"] for r in res.values()):
        raise RuntimeError(f"prepare_nodes failed: {res}")


def stop_train_only(wnames):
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
    print("__STOP__" + json.dumps({{"ok": False, "reason": "foreign_npu_procs", "foreign_pids": foreign}}))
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
print("__STOP__" + json.dumps({{"ok": len(rem) == 0, "stopped": len(pids), "remaining": rem}}))
if rem:
    raise SystemExit(1)
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_group(wnames, lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    ok = True
    for w, r in res.items():
        info = None
        for ln in r["stdout"].splitlines():
            if "__STOP__" in ln:
                info = json.loads(ln.split("__STOP__", 1)[1])
        if not (info and info.get("ok")):
            ok = False
    return ok


def restore_train(wnames):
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
for dev in range(8):
    if dev in existing: continue
    log_path = f"{{TRAIN_DIR}}/rank{{dev}}.log"
    with open(log_path, "ab") as lf, open(os.devnull, "rb") as dn:
        subprocess.Popen([TRAIN_BIN, TRAIN_PY, str(dev), "43200"], cwd="/root", stdin=dn, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
time.sleep(4.0)
alive = sorted({{int(argv[2]) for s in os.listdir("/proc") if s.isdigit()
                 for raw in [open(f"/proc/{{s}}/cmdline", "rb").read()]
                 for argv in [[a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]]
                 if any(TRAIN_PY in a for a in argv) and len(argv) >= 3 and argv[2].isdigit()}})
print("__RESTORE__" + json.dumps({{"ok": len(alive) == 8, "alive": len(alive)}}))
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_group(wnames, lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    ok = True
    for w, r in res.items():
        info = None
        for ln in r["stdout"].splitlines():
            if "__RESTORE__" in ln:
                info = json.loads(ln.split("__RESTORE__", 1)[1])
        if not (info and info.get("ok")):
            ok = False
    return ok


def run_matrix(wnames, run_root, topo_name, port):
    bench_args = [
        "--timeout", "120",
        "--bs", "1024",
        "--row-bytes", "5120", "10240",
        "--qps", "16:8", "24:8",
        "--packs", "1", "--batches", "8",
        "--mesh-transports", "urma",
        "--group-modes", "group32_interleaved", "group32_interleaved_rev", "group32", "group32_rev",
    ]
    def make_cmd(wname, node_idx):
        out_dir = f"{run_root}/nodes/{wname}/results/{topo_name}"
        local_tmp = f"/tmp/tilexr/{USER}/{JOB_NAME}/{topo_name}"
        sh = (
            "set -euo pipefail\n"
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
            "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
            f'export LD_LIBRARY_PATH="{INSTALL_DIR}/lib64:{INSTALL_DIR}/lib:${{LD_LIBRARY_PATH:-}}"\n'
            f'export TILEXR_UDMA_ROOTINFO_PATH="{EID_ROOTINFO}"\n'
            f'export PYTHONPYCACHEPREFIX="{local_tmp}/pycache"\n'
            f'export ASCEND_PROCESS_LOG_PATH="{local_tmp}/plog"\n'
            f'export ASCEND_CACHE_PATH="{local_tmp}/jit_cache"\n'
            f'mkdir -p "{out_dir}" "{local_tmp}/pycache" "{local_tmp}/plog" "{local_tmp}/jit_cache"\n'
            f'python3 "{REPO}/tools/urma_coalesce_bench/run_dispatch.py" '
            f'--build "{BIN_DIR}" --output "{out_dir}" '
            f'--nodes 8 --node-index {node_idx} --comm-ip {COMM_IP} --port {port} '
            + " ".join(bench_args)
            + f' > "{local_tmp}/runner.log" 2>&1\n'
            + 'echo "__DONE__"\n'
        )
        b64 = base64.b64encode(sh.encode()).decode("ascii")
        return f"echo '{b64}' | base64 -d | bash"
    res = run_group(wnames, make_cmd, timeout=360)
    ok = all(r["rc"] == 0 and "__DONE__" in r["stdout"] for r in res.values())
    rows = []
    root = f"{run_root}/nodes/worker-0/results/{topo_name}"
    for p in sorted(glob.glob(root + "/*/result.json")):
        d = json.load(open(p))
        c = d["case"]
        bw = d["bandwidth_gb_s_per_rank"]
        us = d["slowest_rank_us"]
        acl_us = (d.get("acl_slowest_rank_us") or {}).get("p50", 0.0)
        pb = d.get("profile_breakdown_us") or {}
        def pv(k): return (pb.get(k) or {}).get("p50", 0.0)
        rows.append(
            f"{topo_name},{c['six']}:{c['two']},{c['group_mode']},{c['bs']},{c['row_bytes']},"
            f"{us['p50']:.2f},{acl_us:.2f},{bw['total']['p50']:.3f},{bw.get('clos',{}).get('p50',0.0):.3f},"
            f"{pv('six_us'):.2f},{pv('two_us'):.2f},{pv('mesh_us'):.2f},"
            f"{pv('p0_submit_us'):.2f},{pv('p0_drain_us'):.2f},{pv('p1_submit_us'):.2f},{pv('p1_drain_us'):.2f}," + ",".join(f"{(d.get('phase_dist_us') or {}).get(k, {}).get('p50', 0.0):.2f}" for k in ("six_p0_med","six_p0_max","six_p1_med","six_p1_max","two_p0_med","two_p0_max","two_p1_med","two_p1_max"))
        )
    if not ok:
        _, tail, _ = run_on_node(W_BY_NAME["worker-0"],
                                 f"tail -n 25 /tmp/tilexr/{USER}/{JOB_NAME}/{topo_name}/runner.log {root}/batches/qp*/rank0.log 2>/dev/null | tail -c 1000", 20)
        return False, rows, tail
    return True, rows, ""


t0 = time.monotonic()
ts = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
run_root = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/{ts}_phase_swap_bs1024"
out = {"ok": False, "run_root": run_root, "csv": []}
touched = set()
try:
    all_12 = sorted(set(SINGLE_POD + DUAL_POD))
    rebuild_bench()
    prepare_nodes(all_12)

    if not stop_train_only(SINGLE_POD):
        raise RuntimeError("stop_train_only failed on SINGLE_POD")
    touched.update(SINGLE_POD)
    sp_ok, sp_rows, sp_diag = run_matrix(SINGLE_POD, run_root, "single_pod", 29050)
    out["sp_ok"] = sp_ok
    if sp_diag: out["sp_diag"] = sp_diag
    out["csv"].extend(sp_rows)

    restore_4_7 = restore_train(["worker-4", "worker-5", "worker-6", "worker-7"])
    out["restore_4_7"] = restore_4_7
    if restore_4_7:
        for w in ["worker-4", "worker-5", "worker-6", "worker-7"]:
            touched.discard(w)

    if not stop_train_only(["worker-8", "worker-9", "worker-10", "worker-11"]):
        raise RuntimeError("stop_train_only failed on worker-8..11")
    touched.update(["worker-8", "worker-9", "worker-10", "worker-11"])
    dp_ok, dp_rows, dp_diag = run_matrix(DUAL_POD, run_root, "dual_pod", 29070)
    out["dp_ok"] = dp_ok
    if dp_diag: out["dp_diag"] = dp_diag
    out["csv"].extend(dp_rows)

    out["ok"] = bool(sp_ok and dp_ok and len(sp_rows) == 16 and len(dp_rows) == 16)
except Exception as exc:
    out["error"] = str(exc)
finally:
    if touched:
        out["restore_ok"] = restore_train(sorted(touched))
    else:
        out["restore_ok"] = True
    out["elapsed_s"] = round(time.monotonic() - t0, 2)

print("__MA_JSON__" + json.dumps(out, ensure_ascii=False))
