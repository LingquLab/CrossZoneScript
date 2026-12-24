#!/usr/bin/env python3
"""Executed on worker-0: capture exact per-port hccn_tool -g -stat deltas across all 8 CLOS ports during pure cross-pod vs pure same-pod P2P (128 KB)."""
import base64, concurrent.futures, datetime as dt, glob, json, os, re, subprocess, sys, time

USER = "d00943142"
JOB_NAME = "ma-job-b9db057a-c06e-4853-860e-08173a9db68c"
SDK_REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-5c71c0b5"
REPO = "/mnt/sfsturbo/tilexr/workspaces/d00943142/repos/TileXR-dispatch-08ea9037"
INSTALL_DIR = f"{SDK_REPO}/install"
BIN_DIR = f"{REPO}/bin"
TRAIN_PY = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z/train.py"
TRAIN_DIR = "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
TRAIN_BIN = "/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3"
EID_ROOTINFO = f"/tmp/tilexr/{USER}/{JOB_NAME}/hccl_rootinfo_eid.json"
ALL_WORKERS = json.loads("__WORKERS_JSON_B64__")
W_BY_NAME = {w["name"]: w for w in ALL_WORKERS}
COMM_IP = W_BY_NAME["worker-0"]["ip"]

TOUCH_3 = ["worker-0", "worker-1", "worker-8"]
PORTS = [(0, 1), (0, 2), (1, 0), (1, 1), (1, 2), (1, 3), (1, 5), (1, 6)]


def run_on_node(w, cmd, timeout=180):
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


def run_group(wnames, cmd_fn, timeout=180):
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


def read_port_stats(dev_id=0):
    res = {}
    for u, p in PORTS:
        proc = subprocess.run(
            f"hccn_tool -g -stat -i {dev_id} -u {u} -p {p} 2>&1",
            shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
        )
        kv = {}
        for ln in (proc.stdout or "").splitlines():
            m = re.match(r"^\s*([A-Za-z0-9_]+)\s*:\s*(\d+)\s*$", ln)
            if m:
                kv[m.group(1)] = int(m.group(2))
        res[f"{u}/{p}"] = kv
    return res


def diff_stats(before, after):
    out = {}
    for k in before:
        d = {}
        for f, v1 in after[k].items():
            v0 = before[k].get(f, 0)
            if v1 != v0:
                d[f] = v1 - v0
        out[k] = d
    return out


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


def run_one(wnames, run_root, tag, port, mode):
    bench_args = [
        "--timeout", "180",
        "--scenarios", "clos_only",
        "--bs", "1024",
        "--row-bytes", "131072",
        "--qps", "16:8",
        "--packs", "1", "--batches", "8",
        "--mesh-transports", "urma",
        "--group-modes", mode,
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
    before = read_port_stats(0)
    res = run_group(wnames, make_cmd, timeout=240)
    after = read_port_stats(0)
    ok = all(r["rc"] == 0 and "__DONE__" in r["stdout"] for r in res.values())
    bw_val = 0.0
    ps = sorted(glob.glob(f"{run_root}/nodes/worker-0/results/{tag}/*/result.json"))
    if ps:
        d = json.load(open(ps[0]))
        bw_val = ((d.get("bandwidth_gb_s_per_rank") or {}).get("clos") or {}).get("p50") or 0.0
    return ok, bw_val, diff_stats(before, after)


def main():
    t0 = time.monotonic()
    ts = (dt.datetime.utcnow() + dt.timedelta(hours=8)).strftime("%Y%m%d_%H%M%S")
    run_root = f"/mnt/sfsturbo/tilexr/workspaces/{USER}/runs/{ts}_diag_ports"
    os.makedirs(run_root, exist_ok=True)
    stopped_nodes = []
    ok = False
    err_msg = None
    data = {}
    try:
        stop_ok, stopped_nodes, stop_det = stop_train_if_running(TOUCH_3)
        if not stop_ok:
            raise RuntimeError(f"stop_train_if_running failed: {json.dumps(stop_det)[:400]}")
        for tag, wnames, port, mode in [
            ("cross_p2p_uni", ["worker-0", "worker-8"], 29600, "p2p_uni_tailcqe"),
            ("cross_p2p_bi", ["worker-0", "worker-8"], 29610, "p2p_tailcqe"),
            ("same_p2p_bi", ["worker-0", "worker-1"], 29620, "p2p_tailcqe"),
        ]:
            rok, bw, diff = run_one(wnames, run_root, tag, port, mode)
            data[tag] = {"ok": rok, "bw": round(bw, 3), "diff": diff}
        ok = all(v["ok"] for v in data.values())
    except Exception as exc:
        err_msg = str(exc)
    finally:
        restore_ok = restore_train(stopped_nodes)
    print("__MA_JSON__" + json.dumps({
        "ok": ok, "error": err_msg, "restore_ok": restore_ok,
        "elapsed_s": round(time.monotonic() - t0, 2), "data": data,
    }))


if __name__ == "__main__":
    main()
