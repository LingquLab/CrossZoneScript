#!/usr/bin/env python3
"""Executed on worker-0 (job b9db057a): rebuild urma_bench (e4653ded) and run 16P & 32P (same-pod & dual-pod) clos_only + clos_fullmesh ramp."""
import base64, concurrent.futures, datetime as dt, glob, json, os, subprocess, sys, time

USER = "d00943142"
JOB_NAME = "ma-job-b9db057a-c06e-4853-860e-08173a9db68c"
SDK_REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-5c71c0b5"
REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-e4653ded"
INSTALL_DIR = f"{SDK_REPO}/install"
BIN_DIR = f"{REPO}/bin"
TRAIN_PY = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_BIN = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"
EID_ROOTINFO = f"/tmp/tilexr/{USER}/{JOB_NAME}/hccl_rootinfo_eid.json"
ALL_WORKERS = json.loads("__WORKERS_JSON_B64__")
W_BY_NAME = {w["name"]: w for w in ALL_WORKERS}
COMM_IP = W_BY_NAME["worker-0"]["ip"]

TOUCH_6 = ["worker-0", "worker-1", "worker-2", "worker-3", "worker-8", "worker-9"]
ROW_BYTES = [5120, 10240, 16384, 20480, 40960, 131072]


def hb(msg):
    print(f"__HB__ {msg}", flush=True)


def run_on_node(w, cmd, timeout=360):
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


def run_group(wnames, cmd_fn, timeout=360):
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
    if os.access(f"{BIN_DIR}/urma_bench", os.X_OK) and os.path.isfile(f"{BIN_DIR}/urma_coalesce_kernel.o"):
        hb("bench_cached")
        return
    local_build = f"/tmp/tilexr/{USER}/{JOB_NAME}/build-e4653ded"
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
        raise RuntimeError(f"rebuild failed rc={rc}: {tail[-800:]}")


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


def stop_train_if_running(wnames):
    py = """
import json, os, signal, subprocess, time
pids = []
for s in os.listdir("/proc"):
    if not s.isdigit(): continue
    pid = int(s)
    try:
        raw = open(f"/proc/{pid}/cmdline", "rb").read()
        argv = [a.decode("utf-8", "replace") for a in raw.split(b"\\x00") if a]
        if any(os.path.basename(a) == "train.py" for a in argv):
            pids.append(pid)
    except Exception:
        pass
p = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{f=1;next} f && /^\\| [0-9]/{print $4}'", shell=True, capture_output=True, text=True)
npu_pids = sorted(set(int(x) for x in p.stdout.split() if x.isdigit()))
foreign = [pid for pid in npu_pids if pid not in pids]
if foreign:
    print("__STOP__" + json.dumps({"ok": False, "reason": "foreign_npu_procs", "foreign_pids": foreign}))
    raise SystemExit(2)
for pid in pids:
    try: os.kill(pid, signal.SIGTERM)
    except ProcessLookupError: pass
if pids:
    deadline = time.monotonic() + 12.0
    while time.monotonic() < deadline:
        if not [pid for pid in pids if os.path.exists(f"/proc/{pid}")]:
            break
        time.sleep(0.5)
    for pid in [pid for pid in pids if os.path.exists(f"/proc/{pid}")]:
        try: os.kill(pid, signal.SIGKILL)
        except ProcessLookupError: pass
rem = []
for _ in range(12):
    p2 = subprocess.run("npu-smi info 2>/dev/null | awk '/Process id/{f=1;next} f && /^\\| [0-9]/{print $4}'", shell=True, capture_output=True, text=True)
    rem = [int(x) for x in p2.stdout.split() if x.isdigit()]
    if not rem:
        break
    time.sleep(1.0)
print("__STOP__" + json.dumps({"ok": len(rem) == 0, "stopped": len(pids), "remaining": rem}))
if rem:
    raise SystemExit(1)
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    res = run_group(wnames, lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    ok = True
    stopped_nodes = []
    details = {}
    for w, r in res.items():
        info = None
        for ln in r["stdout"].splitlines():
            if "__STOP__" in ln:
                info = json.loads(ln.split("__STOP__", 1)[1])
        if not (info and info.get("ok")):
            ok = False
            details[w] = {"rc": r["rc"], "info": info}
        elif info.get("stopped", 0) > 0:
            stopped_nodes.append(w)
    return ok, stopped_nodes, details


def restore_train(wnames):
    if not wnames:
        return True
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
if os.path.isfile(TRAIN_PY):
    for dev in range(8):
        log_path = f"{{TRAIN_DIR}}/rank{{dev}}.log"
        with open(log_path, "ab") as lf, open(os.devnull, "rb") as dn:
            subprocess.Popen([TRAIN_BIN, TRAIN_PY, str(dev), "43200"], cwd="/root", stdin=dn, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
    time.sleep(3.5)
print("__RESTORE_OK__")
"""
    b64 = base64.b64encode(py.encode()).decode("ascii")
    run_group(wnames, lambda w, i: f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'", timeout=60)
    return True


def run_topo(wnames, run_root, tag, port, group_mode):
    n_nodes = len(wnames)
    bench_args = [
        "--timeout", "240",
        "--scenarios", "clos_only", "clos_fullmesh",
        "--bs", "1024",
        "--row-bytes", *[str(x) for x in ROW_BYTES],
        "--qps", "16:8",
        "--packs", "1", "--batches", "8",
        "--mesh-transports", "urma",
        "--group-modes", group_mode,
    ]
    def make_cmd(wname, node_idx):
        out_dir = f"{run_root}/nodes/{wname}/results/{tag}"
        local_tmp = f"/tmp/tilexr/{USER}/{JOB_NAME}/{tag}"
        sh = (
            "set -euo pipefail\n"
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh\n"
            "export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.2.2\n"
            f'export LD_LIBRARY_PATH="{INSTALL_DIR}/lib64:{INSTALL_DIR}/lib:${{LD_LIBRARY_PATH:-}}"\n'
            f'export TILEXR_UDMA_ROOTINFO_PATH="{EID_ROOTINFO}"\n'
            'export TILEXR_UDMA_JFS_FLAG="2"\n'
            'export TILEXR_UDMA_TP_TYPE="1"\n'
            'export TILEXR_UDMA_SHARE_TP="1"\n'
            f'export PYTHONPYCACHEPREFIX="{local_tmp}/pycache"\n'
            f'export ASCEND_PROCESS_LOG_PATH="{local_tmp}/plog"\n'
            f'export ASCEND_CACHE_PATH="{local_tmp}/jit_cache"\n'
            f'mkdir -p "{out_dir}" "{local_tmp}/pycache" "{local_tmp}/plog" "{local_tmp}/jit_cache"\n'
            f'python3 "{REPO}/tools/urma_coalesce_bench/run_dispatch.py" '
            f'--build "{BIN_DIR}" --output "{out_dir}" '
            f'--nodes {n_nodes} --node-index {node_idx} --comm-ip {COMM_IP} --port {port} '
            + " ".join(bench_args)
            + f' > "{local_tmp}/runner.log" 2>&1\n'
            + 'echo "__DONE__"\n'
        )
        b64 = base64.b64encode(sh.encode()).decode("ascii")
        return f"echo '{b64}' | base64 -d | bash"
    res = run_group(wnames, make_cmd, timeout=360)
    ok = all(r["rc"] == 0 and "__DONE__" in r["stdout"] for r in res.values())
    rows = []
    root = f"{run_root}/nodes/worker-0/results/{tag}"
    for p in sorted(glob.glob(root + "/*/result.json")):
        d = json.load(open(p))
        c = d["case"]
        bw = d["bandwidth_gb_s_per_rank"]
        us = d["slowest_rank_us"]
        pb = d.get("profile_breakdown_us") or {}
        def pv(k): return (pb.get(k) or {}).get("p50", 0.0)
        rows.append(
            f"{tag},{c['scenario']},{c['row_bytes']},"
            f"{us['p50']:.2f},{bw['total']['p50']:.3f},{bw.get('clos',{}).get('p50',0.0):.3f},"
            f"{pv('six_us'):.2f},{pv('two_us'):.2f},{pv('mesh_us'):.2f}"
        )
    err = ""
    if not ok:
        run_group(wnames, lambda w, i: "pkill -9 -f urma_bench 2>/dev/null || true", timeout=20)
        lines = []
        lp = f"{root}/batches/qp16_8/rank0.log"
        if os.path.isfile(lp):
            for ln in open(lp, encoding="utf-8", errors="replace"):
                if "ERROR" in ln or "FAIL" in ln:
                    lines.append(ln.strip())
        err = " | ".join(lines[-6:])[:300]
    return ok, rows, err


t0 = time.monotonic()
ts = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
run_root = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/{ts}_16p_32p_bw"
out = {"ok": False, "run_root": run_root, "csv": [], "errs": {}}
stopped_nodes = []
try:
    hb("rebuild")
    rebuild_bench()
    hb("prepare")
    prepare_nodes(TOUCH_6)
    hb("check_stop")
    stop_ok, stopped_nodes, stop_details = stop_train_if_running(TOUCH_6)
    if not stop_ok:
        raise RuntimeError(f"stop_train_if_running failed: {json.dumps(stop_details, ensure_ascii=False)[:400]}")

    runs = [
        ("16p_same_pod", ["worker-0", "worker-1"], 29600, "flat64_tailcqe"),
        ("16p_dual_pod", ["worker-0", "worker-8"], 29620, "flat64_tailcqe"),
        ("32p_same_pod", ["worker-0", "worker-1", "worker-2", "worker-3"], 29640, "standalone32_tailcqe"),
        ("32p_dual_pod", ["worker-0", "worker-1", "worker-8", "worker-9"], 29660, "standalone32_tailcqe"),
    ]
    all_ok = True
    for tag, wnames, port, gmode in runs:
        hb(f"run_{tag}")
        ok, rows, err = run_topo(wnames, run_root, tag, port, gmode)
        out["csv"].extend(rows)
        if not ok:
            all_ok = False
            out["errs"][tag] = err

    out["ok"] = bool(all_ok and len(out["csv"]) == len(runs) * 2 * len(ROW_BYTES))
except Exception as exc:
    out["error"] = str(exc)
finally:
    hb("cleanup")
    if stopped_nodes:
        out["restore_ok"] = restore_train(stopped_nodes)
    else:
        run_group(TOUCH_6, lambda w, i: "pkill -9 -f urma_bench 2>/dev/null || true", timeout=20)
        out["restore_ok"] = True
    out["elapsed_s"] = round(time.monotonic() - t0, 2)

print("__MA_JSON__" + json.dumps(out, ensure_ascii=False))
