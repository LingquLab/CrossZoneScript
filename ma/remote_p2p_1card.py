#!/usr/bin/env python3
"""Executed on worker-0 (job b9db057a): build b8caf399 (1/2/4/8-card P2P scaling) and run cross-pod + same-pod diagnostics."""
import base64, concurrent.futures, datetime as dt, glob, json, os, subprocess, sys, time

USER = "d00943142"
JOB_NAME = "ma-job-b9db057a-c06e-4853-860e-08173a9db68c"
SDK_REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-5c71c0b5"
BASE_REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-0f255cb9"
REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-b8caf399"
INSTALL_DIR = f"{SDK_REPO}/install"
BIN_DIR = f"{REPO}/bin"
TRAIN_PY = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_BIN = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"
EID_ROOTINFO = f"/tmp/tilexr/{USER}/{JOB_NAME}/hccl_rootinfo_eid.json"
ALL_WORKERS = json.loads("__WORKERS_JSON_B64__")
OVERLAY_B64 = "__OVERLAY_TAR_GZ_B64__"
W_BY_NAME = {w["name"]: w for w in ALL_WORKERS}
COMM_IP = W_BY_NAME["worker-0"]["ip"]

TOUCH_3 = ["worker-0", "worker-1", "worker-8"]


def hb(msg):
    print(f"__HB__ {msg}", flush=True)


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
    if os.access(f"{BIN_DIR}/urma_bench", os.X_OK) and os.path.isfile(f"{BIN_DIR}/urma_coalesce_kernel.o"):
        hb("bench_cached")
        return
    local_build = f"/tmp/tilexr/{USER}/{JOB_NAME}/build-b8caf399"
    overlay_path = f"/tmp/tilexr/{USER}/{JOB_NAME}/overlay-b8caf399.tar.gz"
    os.makedirs(os.path.dirname(overlay_path), exist_ok=True)
    with open(overlay_path, "wb") as f:
        f.write(base64.b64decode(OVERLAY_B64))
    sh = (
        "set -euo pipefail\n"
        f'rm -rf "{REPO}.staging" "{REPO}"\n'
        f'mkdir -p "{REPO}.staging/tools"\n'
        f'ln -s "{SDK_REPO}/src" "{REPO}.staging/src"\n'
        f'ln -s "{SDK_REPO}/include" "{REPO}.staging/include"\n'
        f'ln -s "{SDK_REPO}/3rdparty" "{REPO}.staging/3rdparty"\n'
        f'cp -a "{BASE_REPO}/tools/urma_coalesce_bench" "{REPO}.staging/tools/urma_coalesce_bench"\n'
        f'tar xzf "{overlay_path}" -C "{REPO}.staging"\n'
        f'mv "{REPO}.staging" "{REPO}"\n'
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
        raise RuntimeError(f"rebuild failed rc={rc}: {se[-300:]} {tail[-600:]}")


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
import os, signal, subprocess, time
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


def run_batch(wnames, run_root, tag, port, modes, rbs):
    bench_args = [
        "--timeout", "180",
        "--scenarios", "clos_only",
        "--bs", "1024",
        "--row-bytes", *[str(x) for x in rbs],
        "--qps", "16:8",
        "--packs", "1", "--batches", "8",
        "--mesh-transports", "urma",
        "--group-modes", *modes,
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
            f'--nodes 2 --node-index {node_idx} --comm-ip {COMM_IP} --port {port} '
            + " ".join(bench_args)
            + f' > "{local_tmp}/runner.log" 2>&1\n'
            + 'echo "__DONE__"\n'
        )
        b64 = base64.b64encode(sh.encode()).decode("ascii")
        return f"echo '{b64}' | base64 -d | bash"
    res = run_group(wnames, make_cmd, timeout=300)
    ok = all(r["rc"] == 0 and "__DONE__" in r["stdout"] for r in res.values())
    diag = None
    if not ok:
        _, log_tail, _ = run_on_node(W_BY_NAME["worker-0"], f"tail -n 25 '/tmp/tilexr/{USER}/{JOB_NAME}/{tag}/runner.log' 2>/dev/null || true", timeout=20)
        _, r0_tail, _ = run_on_node(W_BY_NAME["worker-0"], f"tail -n 15 '{run_root}/nodes/worker-0/results/{tag}/batches/qp16_8/rank0.log' 2>/dev/null || true", timeout=20)
        diag = (log_tail[-300:] + " || R0: " + r0_tail[-300:])
    return ok, diag


def collect_csv(run_root, tag, topo):
    out_dir = f"{run_root}/nodes/worker-0/results/{tag}"
    rows = []
    for p in sorted(glob.glob(f"{out_dir}/*/result.json")):
        d = json.load(open(p))
        if d.get("passed") is False:
            continue
        c = d["case"]
        bw = d.get("bandwidth_gb_s_per_rank") or {}
        pb = d.get("profile_breakdown_us") or {}
        kernel_us = (pb.get("kernel_us") or {}).get("p50") or d["slowest_rank_us"]["p50"]
        clos_bw = (bw.get("clos") or {}).get("p50") or 0.0
        six_us = (pb.get("six_us") or {}).get("p50") or 0.0
        two_us = (pb.get("two_us") or {}).get("p50") or 0.0
        div = d.get("bandwidth_divisor") or d.get("world") or 16
        six_b = sum(r.get("clos_six_bytes", 0) for r in (d.get("rank_ledger") or [])) / max(1, div)
        two_b = sum(r.get("clos_two_bytes", 0) for r in (d.get("rank_ledger") or [])) / max(1, div)
        six_bw = (six_b / (1000.0 * six_us)) if six_us > 0 else 0.0
        two_bw = (two_b / (1000.0 * two_us)) if two_us > 0 else 0.0
        rows.append(
            f"{topo},{c['group_mode']},{c['row_bytes']},{div},"
            f"{kernel_us:.2f},{clos_bw:.3f},{six_bw:.3f},{two_bw:.3f}"
        )
    return rows


def main():
    t0 = time.monotonic()
    ts = (dt.datetime.utcnow() + dt.timedelta(hours=8)).strftime("%Y%m%d_%H%M%S")
    run_root = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/{ts}_p2p_1card_scale"
    os.makedirs(run_root, exist_ok=True)
    stopped_nodes = []
    csv_rows = []
    errs = {}
    ok = False
    err_msg = None
    try:
        hb("rebuild")
        rebuild_bench()
        hb("prepare")
        prepare_nodes(TOUCH_3)
        stop_ok, stopped_nodes, stop_det = stop_train_if_running(TOUCH_3)
        if not stop_ok:
            raise RuntimeError(f"stop_train_if_running failed: {json.dumps(stop_det)[:400]}")

        modes = [
            "p2p_1card_uni_tailcqe",
            "p2p_1card_fan8_uni_tailcqe",
            "p2p_1card_bi_tailcqe",
            "p2p_2card_uni_tailcqe",
            "p2p_4card_uni_tailcqe",
            "p2p_uni_tailcqe",
        ]
        rbs = [40960, 131072]

        hb("run_cross_pod")
        rok1, rdiag1 = run_batch(["worker-0", "worker-8"], run_root, "cross_pod", 29700, modes, rbs)
        if not rok1:
            errs["cross_pod"] = rdiag1
        csv_rows.extend(collect_csv(run_root, "cross_pod", "cross_pod"))

        hb("run_same_pod")
        rok2, rdiag2 = run_batch(["worker-0", "worker-1"], run_root, "same_pod", 29720, modes, rbs)
        if not rok2:
            errs["same_pod"] = rdiag2
        csv_rows.extend(collect_csv(run_root, "same_pod", "same_pod"))

        ok = len(csv_rows) > 0 and len(errs) == 0
    except Exception as exc:
        err_msg = str(exc)
    finally:
        restore_ok = restore_train(stopped_nodes)
    print("__MA_JSON__" + json.dumps({
        "ok": ok,
        "error": err_msg,
        "errs": errs,
        "run_root": run_root,
        "restore_ok": restore_ok,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "csv": csv_rows,
    }))


if __name__ == "__main__":
    main()
